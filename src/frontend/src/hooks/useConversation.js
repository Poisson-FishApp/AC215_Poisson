// The conversation: the photo -> location -> crop -> species -> regulations flow, and the chat.
//
// The chat is a list of items (messages, and cards with buttons in them). A card that needs an
// answer is shown with ask(), which resolves once the angler answers it (answer(id, value)), so
// each flow below reads top to bottom. Starting over bumps the conversation number; a flow that
// finds the number changed while it waited stops, so late replies from an old chat are dropped.
//
// Each photo is a catch. Adding another photo keeps the conversation (and the location, unless the
// new photo has its own GPS); the latest catch is the active one, whose species the questions are
// about, and the angler can switch back to an earlier catch.
//
// Where a photo was caught: its own GPS; else, for a photo taken just now with location allowed, the
// phone's location (lib/deviceLocation.js: phone browsers strip GPS from photos); else the last
// catch's place; else the angler is asked.

import { useCallback, useMemo, useRef, useState } from 'react';
import * as api from '../api.js';
import { placeLabel, speciesName } from '../lib/format.js';
import {
    canLocate, deviceContext, isFresh, locationAccess, needsCheck, setAutoLocation, startDevicePosition,
} from '../lib/deviceLocation.js';

const EMPTY_CATCH = {
    photoUrl: null,      // the photo shown in the catch panel (the confirmed crop, else the photo)
    species: null,       // display name of the identified species
    scientificName: null,
    confidence: null,
    guesses: null,       // top guesses when the species couldn't be confirmed
    noFish: false,       // the classifier found no fish
    identifying: false,
    ragKeys: [],         // the species' keys for the regulations search
    photo: null,         // the photo (a File), to identify again if the location changes
    croppedPhoto: null,  // the auto-crop the angler confirmed (a File), classified instead of the photo
    cropAsked: false,    // the crop question was answered for this photo
    detection: null,     // what the detector found in the photo (every fish), asked once per photo
    boxIndex: 0,         // which of the detector's fish this catch is
    speciesKey: null,    // the classifier's class key for the species (sent back with feedback)
    topK: [],            // the classifier's top guesses, as {name, scientificName, confidence}
    model: null,         // which classifier release answered
    feedback: null,      // 'sent' | 'failed' once the angler corrected the species
    corrected: false,    // the species is the angler's correction, not the classifier's
    from: null,          // 'explore' | 'log': a fish asked about from there, without a new photo
    logId: null,         // the log entry it came from
};

let nextItemId = 1;

export default function useConversation() {
    const [screen, setScreen] = useState('start');   // 'start' | 'chat'
    const [items, setItems] = useState([]);
    const [busy, setBusyState] = useState(false);
    const [catches, setCatches] = useState([]);       // every photo in this conversation
    const [activeKey, setActiveKey] = useState(null);   // the catch the questions are about
    const [place, setPlace] = useState(null);           // the confirmed LocationContext

    // Mutable conversation state the flows read while they run
    const conv = useRef(0);
    const s = useRef({
        species: null,        // display name, sent with each question
        ragKeys: [],          // the species' keys for the regulations search
        history: [],          // [{role: 'user' | 'bot', text}], sent with each question
        place: null,          // confirmed LocationContext, sent with each question
        photo: null,          // the photo, to identify again if the location changes
        photoUrl: null,       // the photo as uploaded (an object URL), for the crop card
        croppedPhoto: null,   // the auto-crop the angler confirmed (a File), classified instead of the photo
        cropAsked: false,     // the crop question was answered for this photo; don't ask again
        detection: null,      // the detector's answer for the photo (every fish), fetched once per photo
        boxIndex: 0,          // which of its fish this catch is
        moreFishOffered: false, // "identify the next fish too?" was asked for this catch
        speciesKey: null,     // the classifier's class key, sent back with feedback
        activeKey: null,      // the active catch
        busy: false,
    });
    const pending = useRef(new Map());   // card id -> resolve
    const objectUrls = useRef([]);

    // ---------------------------------------------------------------- items
    const push = useCallback((item) => {
        const id = item.id || nextItemId++;
        setItems((list) => [...list, { ...item, id }]);
        return id;
    }, []);
    const update = useCallback((id, changes) => {
        setItems((list) => list.map((item) => (item.id === id ? { ...item, ...changes } : item)));
    }, []);
    const remove = useCallback((id) => {
        setItems((list) => list.filter((item) => item.id !== id));
    }, []);
    const typing = useCallback((text) => push({ type: 'typing', text }), [push]);
    const setBusy = useCallback((value) => {
        s.current.busy = value;
        setBusyState(value);
    }, []);
    // Update the active catch (as it was when the flow started: a late reply never edits another one)
    const patchCatch = useCallback((changes, key = s.current.activeKey) => {
        setCatches((list) => list.map((c) => (c.key === key ? { ...c, ...changes } : c)));
    }, []);
    const objectUrl = (blob) => {
        const url = URL.createObjectURL(blob);
        objectUrls.current.push(url);
        return url;
    };

    /** Show a card and wait for the angler's answer to it. */
    const ask = useCallback((item) => new Promise((resolve) => {
        const id = item.id || nextItemId++;
        pending.current.set(id, resolve);
        push({ ...item, id });
    }), [push]);

    /** A card's answer: freeze the card (its buttons can't be pressed again) and resume its flow. */
    const answer = useCallback((id, value) => {
        const resolve = pending.current.get(id);
        if (!resolve) return;
        pending.current.delete(id);
        update(id, { done: true, value });
        resolve(value);
    }, [update]);

    const addUserMessage = useCallback((text) => {
        s.current.history.push({ role: 'user', text });
        push({ type: 'user', text });
    }, [push]);

    const addBotMessage = useCallback((text, extra = {}) => {
        if (!extra.error) s.current.history.push({ role: 'bot', text });
        push({ type: 'bot', text, sources: [], ...extra });
    }, [push]);

    // ---------------------------------------------------------------- start over
    const reset = useCallback(() => {
        conv.current++;
        pending.current.clear();
        objectUrls.current.forEach((url) => URL.revokeObjectURL(url));
        objectUrls.current = [];
        s.current = { species: null, ragKeys: [], history: [], place: null, photo: null, photoUrl: null,
                      croppedPhoto: null, cropAsked: false, detection: null, boxIndex: 0, moreFishOffered: false,
                      speciesKey: null, activeKey: null, busy: false };
        setItems([]);
        setBusyState(false);
        setCatches([]);
        setActiveKey(null);
        setPlace(null);
    }, []);

    const goHome = useCallback(() => {
        reset();
        setScreen('start');
    }, [reset]);

    // ---------------------------------------------------------------- chat
    async function askQuestion(message) {
        const id = conv.current;
        setBusy(true);
        const t = typing('Fishing up answers');
        try {
            const st = s.current;
            const reply = await api.sendChatMessage({ message, species: st.species, history: st.history,
                                                      location: st.place, ragKeys: st.ragKeys });
            if (id !== conv.current) return;
            addBotMessage(reply.answer, { sources: reply.sources || [], answer: true });
        } catch (error) {
            if (id !== conv.current) return;
            console.error(error);
            addBotMessage(error.status === 429
                ? "You're asking questions faster than I can answer. Please wait a minute and try again."
                : 'Sorry, something went wrong getting that answer.',
            { error: true, retry: { message } });
        } finally {
            remove(t);
            if (id === conv.current) setBusy(false);
        }
    }

    const send = (text) => {
        const message = text.trim();
        if (!message || s.current.busy) return;
        addUserMessage(message);
        askQuestion(message);
    };

    const retry = (itemId, message) => {
        if (s.current.busy) return;
        remove(itemId);
        askQuestion(message);
    };

    // ---------------------------------------------------------------- location
    /** Use this location from now on. `origin`: 'photo' (its GPS), 'device' (found automatically), or null. */
    function settlePlace(context, origin = null) {
        s.current.place = context;
        setPlace(context);
        push({ type: 'place', context, fromPhoto: origin === 'photo', fromDevice: origin === 'device' });
    }

    /** "Ask me each time" on a place found automatically: stop using the phone's location on its own. */
    const stopAutoLocation = useCallback((cardId) => {
        setAutoLocation(false);
        update(cardId, { autoOff: true });
    }, [update]);

    /** Pick a state, a federal region, or outside US waters, and the date. Resolves to a LocationContext, or null. */
    async function chooseFromList(photoContext) {
        const id = conv.current;
        let choices;
        try {
            choices = await api.getJurisdictions();
        } catch (error) {
            if (id !== conv.current) return null;
            console.error(error);
            addBotMessage("Sorry, I can't look up locations right now. Let's carry on without one.", { error: true });
            return null;
        }
        if (id !== conv.current) return null;

        const photoDate = photoContext && photoContext.photo_taken_at ? photoContext.catch_date : null;
        const choice = await ask({ type: 'chooseList', choices, photoDate });
        if (id !== conv.current) return null;
        try {
            const context = await api.locate({
                jurisdiction: choice.jurisdiction,
                nearest_state: choice.landing || null,
                // The angler's date only if they changed it; otherwise the photo's or today's
                catch_date: choice.dateChanged ? choice.date : null,
                photo_taken_at: photoContext ? photoContext.photo_taken_at : null,
            });
            return id === conv.current ? context : null;
        } catch (error) {
            if (id !== conv.current) return null;
            console.error(error);
            addBotMessage("Sorry, that didn't work. Let's carry on without a location.", { error: true });
            return null;
        }
    }

    /**
     * The device's GPS, confirmed by the angler. Resolves to a LocationContext, or null.
     * `auto`: found without asking (a photo just taken): used as is unless it needs checking
     * (needsCheck); `pending`: a position already being found.
     */
    async function locateDevice(photoContext, { auto = false, pending = null } = {}) {
        const id = conv.current;
        const t = typing(auto ? 'Finding where you are' : 'Finding your location');
        let context;
        try {
            context = await deviceContext(photoContext, pending);
        } catch (error) {
            remove(t);
            if (id !== conv.current) return null;
            console.warn(error);
            addBotMessage(error.geolocation
                ? "I couldn't get your location. Please choose from the list."
                : "Sorry, I couldn't work out where that is. Please choose from the list.", { error: true });
            return chooseFromList(photoContext);
        }
        remove(t);
        if (id !== conv.current) return null;
        if (auto && !needsCheck(context)) return { ...context, auto: true };

        // Is this where the fish was caught (and when)?
        const choice = await ask({ type: 'confirmWhere', context });
        if (id !== conv.current) return null;
        if (choice.action === 'list') return chooseFromList(photoContext);
        if (choice.jurisdiction === context.jurisdiction && choice.date === context.catch_date) return context;
        // Another jurisdiction or date: record the angler's choice
        try {
            const confirmed = await api.locate({
                jurisdiction: choice.jurisdiction === 'none' ? 'Outside US waters' : choice.jurisdiction,
                nearest_state: context.nearest_state,
                catch_date: choice.date !== context.catch_date ? choice.date : null,
                photo_taken_at: context.photo_taken_at,
            });
            return id === conv.current ? confirmed : null;
        } catch (error) {
            if (id !== conv.current) return null;
            console.error(error);
            return chooseFromList(photoContext);
        }
    }

    /**
     * No GPS in the photo: ask where it was caught. Resolves to a LocationContext, or null (skipped).
     * `fresh`: the photo was just taken, so the current location is likely right; `access`: as
     * locationAccess() says ('off': the angler turned automatic location off, and can turn it on here).
     */
    async function askWhere(photoContext, { fresh = false, access = null } = {}) {
        const id = conv.current;
        // Browsers only share the device's location on https pages (or localhost)
        const choice = await ask({ type: 'askWhere', photoContext, canLocate: canLocate(), fresh,
                                   autoOff: access === 'off', willAsk: access === 'prompt' || access === 'unknown' });
        if (id !== conv.current) return null;
        if (choice === 'deviceAlways') {
            setAutoLocation(true);
            return locateDevice(photoContext);
        }
        if (choice === 'device') return locateDevice(photoContext);
        if (choice === 'list') return chooseFromList(photoContext);
        return null;
    }

    /** Set or change the location from the catch panel or a card: identify again (the classifier depends on it). */
    async function changeLocation(cardId) {
        if (s.current.busy) return;
        const id = conv.current;
        // Freeze the place / set-location cards, so their buttons can't be pressed again
        setItems((list) => list.map((item) => (
            (item.type === 'place' || item.type === 'setLocation') && !item.done ? { ...item, done: true } : item)));
        if (cardId) pending.current.delete(cardId);
        setBusy(true);
        const context = await chooseFromList(s.current.place);
        if (id !== conv.current) return;
        if (context) settlePlace(context);
        if (context && s.current.photo) await identifyAndAnswer(s.current.photo);
        else setBusy(false);
    }

    // ---------------------------------------------------------------- crop and identify
    /** The detector's fish as boxes (image pixels), most confident first. */
    const detectionBoxes = (detection) => (
        detection.boxes && detection.boxes.length ? detection.boxes.map((b) => b.box) : [detection.box]
    );

    /** Crop the photo to a box (image pixels, as stored). Resolves to a File, or null if it couldn't. */
    async function cropPhoto(file, detection, [x1, y1, x2, y2]) {
        try {
            // imageOrientation 'none' keeps the pixels aligned with the detector, which ignores EXIF rotation
            const bitmap = await createImageBitmap(file, { imageOrientation: 'none' });
            const sx = bitmap.width / detection.width;
            const sy = bitmap.height / detection.height;
            const canvas = document.createElement('canvas');
            canvas.width = Math.max(1, Math.round((x2 - x1) * sx));
            canvas.height = Math.max(1, Math.round((y2 - y1) * sy));
            canvas.getContext('2d')
                .drawImage(bitmap, x1 * sx, y1 * sy, canvas.width, canvas.height, 0, 0, canvas.width, canvas.height);
            return await new Promise((resolve) => {
                canvas.toBlob((blob) => resolve(blob ? new File([blob], 'crop.jpg', { type: 'image/jpeg' }) : null),
                    'image/jpeg', 0.92);
            });
        } catch (error) {
            console.error(error);
            return null;
        }
    }

    /**
     * Show the detector's boxes on the photo, with the chosen one adjustable. Resolves to
     * {file, index}: the cropped photo (a File) and which fish it is, or file null for the full photo.
     */
    async function confirmCrop(file, detection, index) {
        const boxes = detectionBoxes(detection);
        const choice = await ask({ type: 'crop', url: s.current.photoUrl, width: detection.width,
                                   height: detection.height, boxes, index });
        addUserMessage(choice.use ? "Yes, that's my fish" : 'No, use the full photo');
        if (!choice.use) return { file: null, index };
        return { file: await cropPhoto(file, detection, choice.box), index: choice.index };
    }

    /** The detector saw more fish than this catch: offer to identify the next one (not blocking the chat). */
    function offerMoreFish(file) {
        const id = conv.current;
        const st = s.current;
        const boxes = st.detection && st.detection.found ? detectionBoxes(st.detection) : [];
        const remaining = boxes.length - (st.boxIndex + 1);
        if (remaining <= 0 || st.moreFishOffered) return;
        st.moreFishOffered = true;
        const next = st.boxIndex + 1;
        const detection = st.detection;
        ask({ type: 'moreFish', remaining }).then((yes) => {
            if (!yes || id !== conv.current || s.current.busy) return;
            addUserMessage('Yes, the next fish');
            identifyNextFish(file, detection, next);
        });
    }

    /** Another catch from the same photo: the detector's next fish, with the same location. */
    async function identifyNextFish(file, detection, index) {
        beginCatch(file, { detection, boxIndex: index });
        await identifyAndAnswer(file);
    }

    /** Identify the fish in the photo, then the first answer: species and its regulations. */
    async function identifyAndAnswer(file) {
        const id = conv.current;
        const st = s.current;
        const key = st.activeKey;
        setBusy(true);

        // Auto-crop: when the detector finds a fish, preview the crop and ask first. Asked once
        // per photo; identifying again after a location change reuses the angler's answer.
        if (!st.cropAsked) {
            const t = typing('Looking for the fish');
            try {
                // Asked once per photo: a second catch from the same photo reuses the detection
                const detection = st.detection || await api.detectFish(file);
                if (id !== conv.current) return;
                st.detection = detection;
                patchCatch({ detection }, key);
                if (detection.enabled && detection.found) {
                    remove(t);
                    st.cropAsked = true;
                    const crop = await confirmCrop(file, detection, st.boxIndex);
                    if (id !== conv.current) return;
                    st.croppedPhoto = crop.file;
                    st.boxIndex = crop.index;
                    patchCatch({ cropAsked: true, croppedPhoto: st.croppedPhoto, boxIndex: st.boxIndex,
                                 ...(st.croppedPhoto ? { photoUrl: objectUrl(st.croppedPhoto) } : {}) }, key);
                }
            } catch (error) {
                console.error(error);   // the preview is optional: fall back to the plain flow
            } finally {
                remove(t);
            }
        }

        st.species = null;
        st.ragKeys = [];
        st.speciesKey = null;
        patchCatch({ species: null, scientificName: null, confidence: null, guesses: null, noFish: false,
                     ragKeys: [], identifying: true, speciesKey: null, topK: [], model: null, feedback: null,
                     corrected: false }, key);
        const t = typing('Identifying your fish');
        let result;
        try {
            // crop=false once the angler has answered: the photo sent is already the one they chose
            result = await api.identifyFish(st.croppedPhoto || file, st.place, !st.cropAsked);
        } catch (error) {
            if (id !== conv.current) return;
            console.error(error);
            patchCatch({ identifying: false }, key);
            addBotMessage("Sorry, I couldn't identify that fish. Try another photo, or ask me a question.",
                { error: true });
            setBusy(false);
            return;
        } finally {
            remove(t);
        }
        if (id !== conv.current) return;

        // The classifier's guesses and release: shown as alternatives, and sent back with a correction
        const topK = (result.top_k || []).filter((guess) => guess.species !== 'non_fish')
            .map((guess) => ({ name: speciesName(guess), scientificName: guess.scientific_name,
                               confidence: guess.confidence }));
        st.speciesKey = result.species || null;
        patchCatch({ topK, model: result.model || null, speciesKey: st.speciesKey }, key);

        if (result.confirmed === false) {
            // Not sure enough to name the species: say so, with the classifier's top guesses
            if (result.species === 'non_fish') {
                patchCatch({ identifying: false, noFish: true }, key);
                addBotMessage("I can't find a fish in this photo. Try another photo of the fish, or ask me a question.");
            } else {
                const guesses = topK;
                patchCatch({ identifying: false, guesses }, key);
                const list = guesses.map((g) => `• ${g.name}: ${Math.round(g.confidence * 100)}%`).join('\n');
                const text = "I can't confirm the species from this photo." +
                    (list ? ` It might be:\n${list}\n\n` : ' ') +
                    'Ask me about one of them, or try a closer photo of the fish.';
                st.history.push({ role: 'bot', text });
                push({ type: 'guesses', guesses });
                // Not sure of the species: the angler can still log it, as a guess or by name
                if (guesses.length) push({ type: 'logCatch', catchKey: key });
            }
            setBusy(false);
            offerMoreFish(file);
            return;
        }
        st.species = speciesName(result);
        st.ragKeys = result.rag_keys || [];
        patchCatch({ identifying: false, species: st.species, scientificName: result.scientific_name || null,
                     confidence: result.confidence ?? null, ragKeys: st.ragKeys }, key);
        // message null = no question typed: the species' regulations
        await askQuestion(null);
        if (id !== conv.current) return;
        // Log it right here: the photo, species, place and date are already known
        push({ type: 'logCatch', catchKey: key });
        offerMoreFish(file);
    }

    // ---------------------------------------------------------------- feedback
    /**
     * "Wrong species?": the angler's name for the fish. Sent as feedback (the photo as classified, the
     * prediction and the correction), then the questions are about the corrected species.
     */
    async function correctSpecies(correct) {
        const st = s.current;
        const name = correct.trim();
        if (!name || st.busy || !st.photo) return;
        const id = conv.current;
        const key = st.activeKey;
        const current = catches.find((c) => c.key === key) || EMPTY_CATCH;
        setBusy(true);
        try {
            await api.sendFeedback({
                photo: st.croppedPhoto || st.photo,
                predicted: st.speciesKey,
                correct: name,
                confidence: current.confidence,
                jurisdiction: st.place && st.place.kind !== 'none' ? st.place.jurisdiction : null,
                model: current.model,
            });
        } catch (error) {
            if (id !== conv.current) return;
            console.error(error);
            patchCatch({ feedback: 'failed' }, key);
            setBusy(false);
            return;
        }
        if (id !== conv.current) return;
        st.species = speciesName({ common_name: name });
        st.ragKeys = [];   // the regulations search goes by the name
        patchCatch({ feedback: 'sent', corrected: true, species: st.species, scientificName: null,
                     confidence: null, guesses: null, noFish: false, ragKeys: [] }, key);
        addUserMessage(`It's actually a ${name}.`);
        await askQuestion(null);   // its regulations
    }

    // ---------------------------------------------------------------- photos
    /** A new catch: the active one from now on. `extra`: a further fish from an already-detected photo. */
    function beginCatch(file, extra = {}) {
        const st = s.current;
        const key = nextItemId++;
        const url = extra.detection ? st.photoUrl : objectUrl(file);
        Object.assign(st, { photo: file, photoUrl: url, croppedPhoto: null, cropAsked: false, species: null, ragKeys: [],
                            detection: extra.detection || null, boxIndex: extra.boxIndex || 0, moreFishOffered: false,
                            speciesKey: null, activeKey: key });
        setCatches((list) => [...list, { ...EMPTY_CATCH, key, photoUrl: url, photo: file, ...extra }]);
        setActiveKey(key);
        push({ type: 'image', url, catchKey: key });
    }

    /**
     * Photo -> location (from the photo, the phone, the last catch's, or the angler's) -> identify -> answer
     * `camera`: taken just now with a camera button (PhotoPicker), rather than picked from the library
     */
    async function runPhoto(file, { camera = false } = {}) {
        const id = conv.current;
        const st = s.current;
        beginCatch(file);

        setBusy(true);
        const t = typing('Checking where it was caught');
        // Location already allowed and a photo just taken with the camera: find the phone's position
        // while the photo is checked, in case it has no GPS (the usual case on a phone)
        const access = await locationAccess();
        const pending = access === 'granted' && camera ? startDevicePosition() : null;
        let photoContext = null;
        try {
            photoContext = await api.locatePhoto(file);
        } catch (error) {
            console.error(error);   // no location service: ask instead
        } finally {
            remove(t);
        }
        if (id !== conv.current) return;
        const fresh = isFresh(photoContext, { camera });

        if (photoContext && photoContext.found) {
            // The photo's own GPS: no need to ask, identify right away
            settlePlace(photoContext, 'photo');
        } else if (fresh && access === 'granted') {
            // Just taken, location allowed: where the angler is now, checked only if it's unclear
            const context = await locateDevice(photoContext, { auto: true, pending });
            if (id !== conv.current) return;
            if (context) settlePlace(context, context.auto ? 'device' : null);
        } else if (st.place) {
            // Another fish from the same trip: keep the location, with a button to change it
            push({ type: 'place', context: st.place, reused: true });
        } else {
            const context = await askWhere(photoContext, { fresh, access });
            if (id !== conv.current) return;
            if (context) settlePlace(context);
        }
        await identifyAndAnswer(file);
    }

    /** Flow 1, from the start screen: a new conversation about this photo. `how`: {camera} (runPhoto). */
    function startWithPhoto(file, how) {
        if (!file) return;
        reset();
        setScreen('chat');
        runPhoto(file, how);
    }

    /** Another photo during the chat: keeps the conversation going. */
    function addPhoto(file, how) {
        if (!file) return;
        if (screen !== 'chat') {
            startWithPhoto(file, how);
            return;
        }
        if (s.current.busy) return;
        runPhoto(file, how);
    }

    /** Switch back to an earlier catch: questions are about its species again. */
    function selectCatch(key) {
        const st = s.current;
        if (st.busy || key === st.activeKey) return;
        const c = catches.find((entry) => entry.key === key);
        if (!c) return;
        Object.assign(st, { photo: c.photo, photoUrl: c.photo ? objectUrl(c.photo) : null, croppedPhoto: c.croppedPhoto,
                            cropAsked: c.cropAsked, detection: c.detection, boxIndex: c.boxIndex || 0,
                            moreFishOffered: true, speciesKey: c.speciesKey,
                            species: c.species, ragKeys: c.ragKeys || [], activeKey: key });
        setActiveKey(key);
        push({ type: 'note', url: c.photoUrl,
               text: c.species ? `Now asking about your ${c.species.toLowerCase()}` : 'Back to this photo' });
    }

    /**
     * From the explore map or the log: a new conversation with the place set and a question about a
     * species asked right away. fish: {species (display name), ragKeys, and from the log its
     * scientificName, confidence, corrected, photo (the log's thumbnail, a data URL) and logId}.
     * The fish becomes the conversation's catch, so the panel, the suggested questions and "Add to
     * my log" are about it.
     */
    function startChatAbout(question, place, fish = {}) {
        reset();
        setScreen('chat');
        const st = s.current;
        st.species = fish.species || null;
        st.ragKeys = fish.ragKeys || [];
        if (st.species) {
            const key = nextItemId++;
            st.activeKey = key;
            setCatches([{ ...EMPTY_CATCH, key, species: st.species, ragKeys: st.ragKeys,
                          scientificName: fish.scientificName || null, confidence: fish.confidence ?? null,
                          corrected: Boolean(fish.corrected), photoUrl: fish.photo || null,
                          logId: fish.logId || null, from: fish.logId ? 'log' : 'explore' }]);
            setActiveKey(key);
        }
        if (place && place.jurisdiction) settlePlace(place);
        else push({ type: 'setLocation' });
        addUserMessage(question);
        askQuestion(question);
    }

    /**
     * Flow 2: skip the photo and chat directly. photoFirst (from the log's "Identify a fish"): the
     * chat opens ready for a photo instead, which then asks where it was caught as usual.
     */
    function startChat({ photoFirst = false } = {}) {
        reset();
        setScreen('chat');
        if (photoFirst) {
            addBotMessage("Send me a photo of your fish and I'll identify it and look up its rules. " +
                'Tap the camera to add one, or ask me a question.');
            return;
        }
        addBotMessage('Hi! Ask me anything about recreational fishing regulations. ' +
            "Tell me where you're fishing for the most accurate answer.");
        push({ type: 'setLocation' });
    }

    const catchInfo = useMemo(() => ({
        ...EMPTY_CATCH, ...(catches.find((c) => c.key === activeKey) || {}), place,
    }), [catches, activeKey, place]);

    // Suggested questions: about the active species (beyond the first answer's keep / size / bag /
    // season), or general ones
    const where = place ? placeLabel(place) : null;
    const suggestions = useMemo(() => {
        if (catchInfo.species) {
            const fish = catchInfo.species.toLowerCase();
            return [`Tell me more about the ${fish} rules`, 'Any gear or bait rules?',
                where ? `Do I need a license in ${where}?` : 'Do I need a fishing license?'];
        }
        return [where ? `What fishing license do I need in ${where}?` : 'What fishing license do I need?',
            'What are the red snapper rules?', 'Which species are catch-and-release only?'];
    }, [catchInfo.species, where]);

    return {
        screen, items, busy, catchInfo, catches, activeKey, suggestions,
        startWithPhoto, addPhoto, selectCatch, startChat, goHome, send, retry, answer, changeLocation,
        stopAutoLocation, correctSpecies, startChatAbout,
    };
}
