// main.js

// DOM Elements
const startScreen = document.getElementById('start-screen');
const chatScreen = document.getElementById('chat-screen');
const backButton = document.getElementById('back-button');
const photoInput = document.getElementById('photo-input');
const skipButton = document.getElementById('skip-button');
const messages = document.getElementById('messages');
const chatForm = document.getElementById('chat-form');
const chatText = document.getElementById('chat-text');
const sendButton = document.getElementById('send-button');

// Conversation state
let species = null;        // species identified from the photo, if any (its display name)
let ragKeys = [];          // that species' keys for the regulations search
let history = [];          // [{role: 'user' | 'bot', text}], sent with each question
let conversationId = 0;    // bumped on "back", so late replies from an old chat are dropped
let place = null;          // confirmed location of the catch (a LocationContext), sent with each question
let photo = null;          // the photo, to identify again if the location changes
let croppedPhoto = null;   // the auto-crop the angler confirmed (a File), classified instead of the photo
let cropAsked = false;     // the crop question was answered for this photo; don't ask again

// Screens
function showStart() {
    conversationId++;
    species = null;
    ragKeys = [];
    history = [];
    place = null;
    photo = null;
    croppedPhoto = null;
    cropAsked = false;
    messages.innerHTML = '';
    photoInput.value = '';  // lets the same photo be picked again
    chatScreen.classList.add('hidden');
    backButton.classList.add('hidden');
    startScreen.classList.remove('hidden');
}

function showChat() {
    startScreen.classList.add('hidden');
    chatScreen.classList.remove('hidden');
    backButton.classList.remove('hidden');
    chatText.focus();
}

// Messages
function scrollToBottom() {
    messages.scrollTop = messages.scrollHeight;
}

function addUserMessage(text) {
    const bubble = document.createElement('div');
    bubble.className = 'message user';
    bubble.textContent = text;
    messages.appendChild(bubble);
    history.push({ role: 'user', text });
    scrollToBottom();
}

function addImageMessage(file) {
    const bubble = document.createElement('div');
    bubble.className = 'message image';
    const img = document.createElement('img');
    img.src = URL.createObjectURL(file);
    img.alt = 'Your fish photo';
    img.onload = scrollToBottom;
    bubble.appendChild(img);
    messages.appendChild(bubble);
    scrollToBottom();
}

function addBotMessage(text, sources = []) {
    const bubble = document.createElement('div');
    bubble.className = 'message bot';
    bubble.textContent = text;

    // Sources cited in the answer, e.g. [1], with links to the regulation documents
    if (sources.length) {
        const list = document.createElement('ol');
        list.className = 'sources';
        sources.forEach((source) => {
            const item = document.createElement('li');
            const label = `${source.state} – ${source.title}${source.section ? `, ${source.section}` : ''}`;
            if (source.link) {
                const link = document.createElement('a');
                link.href = source.link;
                link.target = '_blank';
                link.rel = 'noopener';
                link.textContent = label;
                item.appendChild(link);
            } else {
                item.textContent = label;
            }
            list.appendChild(item);
        });
        bubble.appendChild(list);
    }

    messages.appendChild(bubble);
    history.push({ role: 'bot', text });
    scrollToBottom();
}

function showTyping(text = 'Fishing up answers...') {
    const typing = document.createElement('div');
    typing.className = 'message typing';
    typing.textContent = text;
    messages.appendChild(typing);
    scrollToBottom();
    return typing;
}

function setBusy(busy) {
    chatText.disabled = busy;
    sendButton.disabled = busy;
    if (!busy) chatText.focus();
}

// Ask the backend, show a typing indicator meanwhile, then the answer
async function ask(message) {
    const id = conversationId;
    setBusy(true);
    const typing = showTyping();
    try {
        const reply = await sendChatMessage({ message, species, history, location: place, ragKeys });
        if (id !== conversationId) return;
        addBotMessage(reply.answer, reply.sources);
    } catch (error) {
        if (id !== conversationId) return;
        console.error(error);
        addBotMessage(error.status === 429
            ? "You're asking questions faster than I can answer. Please wait a minute and try again."
            : 'Sorry, something went wrong. Please try again.');
    } finally {
        typing.remove();
        if (id === conversationId) setBusy(false);
    }
}

// Show the detector's crop and ask the user to confirm it. Resolves to the cropped
// photo (a File, classified instead of the original), or null to use the full photo.
function confirmCrop(file, detection) {
    return new Promise((resolve) => {
        const [x1, y1, x2, y2] = detection.box;
        let canvas = null;

        const bubble = document.createElement('div');
        bubble.className = 'message bot';
        bubble.textContent = 'I found a fish! Is this the one you want identified?';

        const img = document.createElement('img');
        img.className = 'crop-preview';
        img.alt = 'Cropped fish photo';
        bubble.appendChild(img);

        // Crop client-side with the box the detector saw. imageOrientation 'none'
        // keeps the pixels aligned with the server, which ignores EXIF rotation.
        createImageBitmap(file, { imageOrientation: 'none' }).then((bitmap) => {
            const sx = bitmap.width / detection.width;
            const sy = bitmap.height / detection.height;
            canvas = document.createElement('canvas');
            canvas.width = Math.max(1, Math.round((x2 - x1) * sx));
            canvas.height = Math.max(1, Math.round((y2 - y1) * sy));
            canvas.getContext('2d')
                .drawImage(bitmap, x1 * sx, y1 * sy, canvas.width, canvas.height, 0, 0, canvas.width, canvas.height);
            img.src = canvas.toDataURL('image/jpeg', 0.9);
            img.onload = scrollToBottom;
        }).catch(() => img.remove());

        const buttons = document.createElement('div');
        buttons.className = 'crop-buttons';
        const choose = (useCrop, label) => {
            buttons.remove();
            addUserMessage(label);
            if (!useCrop || !canvas) {
                resolve(null);
                return;
            }
            canvas.toBlob((blob) => {
                resolve(blob ? new File([blob], 'crop.jpg', { type: 'image/jpeg' }) : null);
            }, 'image/jpeg', 0.92);
        };
        [[true, "Yes, that's my fish"], [false, 'No, use the full photo']].forEach(([useCrop, label]) => {
            const button = document.createElement('button');
            button.type = 'button';
            button.textContent = label;
            button.addEventListener('click', () => choose(useCrop, label));
            buttons.appendChild(button);
        });
        bubble.appendChild(buttons);

        messages.appendChild(bubble);
        scrollToBottom();
    });
}

// The name anglers use: the common name ("largemouth bass" -> "Largemouth bass"); the scientific
// name only for species without one (some GBIF-added crayfish); the class key from the CNN ("mahi_mahi")
function speciesName(guess) {
    if (!guess.common_name && guess.scientific_name) return guess.scientific_name;
    const common = (guess.common_name || guess.species || '').replace(/_/g, ' ');
    return common.charAt(0).toUpperCase() + common.slice(1);
}

// Not sure enough to name the species: say so, with the classifier's top guesses
function showGuesses(result) {
    if (result.species === 'non_fish') {
        addBotMessage("I can't find a fish in this photo. Try another photo of the fish, or ask me a question.");
        return;
    }
    const guesses = (result.top_k || []).filter((guess) => guess.species !== 'non_fish');
    const list = guesses.map((guess) => `• ${speciesName(guess)}: ${Math.round(guess.confidence * 100)}%`).join('\n');
    addBotMessage("I can't confirm the species from this photo." +
        (list ? ` It might be:\n${list}\n\n` : ' ') +
        'Ask me about one of them, or try a closer photo of the fish.');
}

// Identify the fish in the photo, then the first answer: species and its regulations
async function identifyAndAnswer(file) {
    const id = conversationId;
    setBusy(true);

    // Auto-crop: when the detector finds a fish, preview the crop and ask first. Asked once
    // per photo; re-identifying after a location change reuses the angler's answer.
    if (!cropAsked) {
        const looking = showTyping('Looking for the fish...');
        try {
            const detection = await detectFish(file);
            if (id !== conversationId) return;
            if (detection.enabled && detection.found) {
                looking.remove();
                cropAsked = true;
                croppedPhoto = await confirmCrop(file, detection);
                if (id !== conversationId) return;
            }
        } catch (error) {
            console.error(error);  // the preview is optional: fall back to the plain flow
        } finally {
            looking.remove();
        }
    }

    species = null;
    ragKeys = [];
    const typing = showTyping('Identifying your fish...');
    try {
        // crop=false once the angler has answered: the photo sent is already the one they chose
        const result = await identifyFish(croppedPhoto || file, place, !cropAsked);
        if (id !== conversationId) return;
        if (result.confirmed === false) {
            showGuesses(result);
            setBusy(false);
            return;
        }
        species = speciesName(result);
        ragKeys = result.rag_keys || [];
    } catch (error) {
        if (id !== conversationId) return;
        console.error(error);
        addBotMessage("Sorry, I couldn't identify that fish. Try another photo, or ask me a question.");
        setBusy(false);
        return;
    } finally {
        typing.remove();
    }
    // message null = no question typed
    await ask(null);
}

// Location of the catch -------------------------------------------------------------------
// The photo's own GPS is used right away; the device's GPS is confirmed by the angler first;
// otherwise the angler picks from a list. Only then is the fish identified (the classifier
// favours the species found there).

// "2026-11-08" -> "Nov 8, 2026"
function formatDate(isoDate) {
    if (!isoDate) return '';
    return new Date(`${isoDate}T12:00:00`).toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: 'numeric' });
}

function placeLabel(context) {
    return context.label || (context.kind === 'none' ? 'Outside US waters' : context.jurisdiction);
}

// A bot bubble with controls in it (buttons, a list); not part of the chat history
function addCard(text) {
    const card = document.createElement('div');
    card.className = 'message bot card';
    const p = document.createElement('p');
    p.textContent = text;
    card.appendChild(p);
    messages.appendChild(card);
    scrollToBottom();
    return card;
}

function addButton(parent, text, onClick, secondary = false) {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = secondary ? 'card-button secondary' : 'card-button';
    button.textContent = text;
    button.addEventListener('click', onClick);
    parent.appendChild(button);
    return button;
}

function addDateField(parent, value) {
    const label = document.createElement('label');
    label.className = 'card-field';
    label.textContent = 'Caught on ';
    const input = document.createElement('input');
    input.type = 'date';
    input.value = value || localDate();
    input.max = localDate();
    label.appendChild(input);
    parent.appendChild(label);
    return input;
}

// Freeze a card once it's answered, so old buttons can't be pressed again
function closeCard(card) {
    card.querySelectorAll('button, input, select').forEach((el) => { el.disabled = true; });
    card.classList.add('done');
}

// The location in use, with a button to change it
function showPlace(context, fromPhoto) {
    const card = addCard(`📍 ${placeLabel(context)}${context.catch_date ? ` · caught ${formatDate(context.catch_date)}` : ''}` +
        (fromPhoto ? ' (from your photo)' : ''));
    if (context.photo_age_days > 30) {
        const note = document.createElement('p');
        note.className = 'card-note';
        note.textContent = 'This photo is from a while ago: the rules shown are today\'s.';
        card.appendChild(note);
    }
    addButton(card, 'Change', () => {
        closeCard(card);
        chooseFromList(context, () => {
            // A new location: identify again (the classifier depends on it), then answer again
            if (photo) identifyAndAnswer(photo);
            else setBusy(false);
        });
    }, true);
}

// The location is settled: remember it, show it, carry on
function usePlace(context, fromPhoto, next) {
    place = context;
    showPlace(context, fromPhoto);
    next();
}

// No GPS in the photo: ask where it was caught
function askWhere(photoContext, next) {
    const id = conversationId;
    setBusy(true);
    const card = addCard("Where did you catch it? Your photo doesn't say." +
        (photoContext && photoContext.photo_taken_at ? ` It was taken on ${formatDate(photoContext.catch_date)}.` : ''));
    const actions = document.createElement('div');
    actions.className = 'card-actions';
    card.appendChild(actions);

    // Browsers only share the device's location on https pages (or localhost)
    if (window.isSecureContext && 'geolocation' in navigator) {
        addButton(actions, '📍 Use my current location', () => {
            closeCard(card);
            useDeviceLocation(photoContext, next, id);
        });
    }
    addButton(actions, 'Choose from a list', () => {
        closeCard(card);
        chooseFromList(photoContext, next);
    }, true);
    addButton(actions, 'Skip', () => {
        closeCard(card);
        next();
    }, true);
}

function useDeviceLocation(photoContext, next, id) {
    const typing = showTyping('Finding your location...');
    navigator.geolocation.getCurrentPosition(async (position) => {
        try {
            const context = await locate({
                latitude: position.coords.latitude,
                longitude: position.coords.longitude,
                accuracy_m: position.coords.accuracy,
                photo_taken_at: photoContext ? photoContext.photo_taken_at : null,
            });
            if (id !== conversationId) return;
            confirmWhere(context, photoContext, next);
        } catch (error) {
            if (id !== conversationId) return;
            console.error(error);
            addBotMessage("Sorry, I couldn't work out where that is. Please choose from the list.");
            chooseFromList(photoContext, next);
        } finally {
            typing.remove();
        }
    }, (error) => {
        typing.remove();
        if (id !== conversationId) return;
        console.warn(error);
        addBotMessage("I couldn't get your location. Please choose from the list.");
        chooseFromList(photoContext, next);
    }, { enableHighAccuracy: true, timeout: 15000, maximumAge: 60000 });
}

// The device's GPS: is this where the fish was caught (and when)?
function confirmWhere(context, photoContext, next) {
    const id = conversationId;
    const card = addCard(`Did you catch it ${context.kind === 'none' ? 'outside US waters' : `in ${placeLabel(context)}`}?`);
    let chosen = context.jurisdiction;

    // Within the GPS's uncertainty of a boundary (e.g. state vs federal waters): let the angler pick
    if (context.alternatives && context.alternatives.length) {
        const options = document.createElement('div');
        options.className = 'card-options';
        [context.jurisdiction, ...context.alternatives].forEach((name, i) => {
            const label = document.createElement('label');
            const radio = document.createElement('input');
            radio.type = 'radio';
            radio.name = `where-${Date.now()}`;
            radio.checked = i === 0;
            radio.addEventListener('change', () => { chosen = name; });
            label.appendChild(radio);
            label.append(` ${i === 0 ? placeLabel(context) : name}`);
            options.appendChild(label);
        });
        card.appendChild(options);
    }
    const date = addDateField(card, context.catch_date);
    const actions = document.createElement('div');
    actions.className = 'card-actions';
    card.appendChild(actions);

    addButton(actions, 'Yes', async () => {
        closeCard(card);
        if (chosen === context.jurisdiction && date.value === context.catch_date) {
            usePlace(context, false, next);
            return;
        }
        // Another jurisdiction or date: record the angler's choice
        try {
            const confirmed = await locate({
                jurisdiction: chosen === 'none' ? 'Outside US waters' : chosen,
                nearest_state: context.nearest_state,
                catch_date: date.value !== context.catch_date ? date.value : null,
                photo_taken_at: context.photo_taken_at,
            });
            if (id !== conversationId) return;
            usePlace(confirmed, false, next);
        } catch (error) {
            if (id !== conversationId) return;
            console.error(error);
            chooseFromList(photoContext, next);
        }
    });
    addButton(actions, 'No, choose from a list', () => {
        closeCard(card);
        chooseFromList(photoContext, next);
    }, true);
}

// Pick a state, a federal region, or outside US waters, and the date
async function chooseFromList(photoContext, next) {
    const id = conversationId;
    setBusy(true);
    let choices;
    try {
        choices = await getJurisdictions();
    } catch (error) {
        if (id !== conversationId) return;
        console.error(error);
        addBotMessage("Sorry, I can't look up locations right now. Let's carry on without one.");
        next();
        return;
    }
    if (id !== conversationId) return;

    const card = addCard('Where did you catch it?');
    const select = document.createElement('select');
    select.className = 'card-select';
    const prompt = new Option('Choose a state or federal waters', '');
    prompt.disabled = true;
    prompt.selected = true;
    select.add(prompt);
    const addGroup = (label, names) => {
        const group = document.createElement('optgroup');
        group.label = label;
        names.forEach((name) => group.appendChild(new Option(name.replace('Federal - ', 'Federal waters: '), name)));
        select.appendChild(group);
    };
    addGroup('States', choices.states);
    addGroup('Federal waters (more than 3 miles offshore; 9 off Texas and Gulf Florida)', choices.federal);
    select.add(new Option(choices.outside, choices.outside));
    card.appendChild(select);

    // Federal waters: the state the angler lands in usually has rules too
    const landing = document.createElement('select');
    landing.className = 'card-select hidden';
    landing.add(new Option('Which state will you land in? (optional)', ''));
    choices.states.forEach((name) => landing.add(new Option(name, name)));
    card.appendChild(landing);
    select.addEventListener('change', () => {
        landing.classList.toggle('hidden', !select.value.startsWith('Federal - '));
        done.disabled = !select.value;
    });

    const photoDate = photoContext && photoContext.photo_taken_at ? photoContext.catch_date : null;
    const date = addDateField(card, photoDate);
    const actions = document.createElement('div');
    actions.className = 'card-actions';
    card.appendChild(actions);
    const done = addButton(actions, 'Done', async () => {
        closeCard(card);
        try {
            const context = await locate({
                jurisdiction: select.value,
                nearest_state: select.value.startsWith('Federal - ') && landing.value ? landing.value : null,
                // The angler's date only if they changed it; otherwise the photo's or today's
                catch_date: date.value !== (photoDate || localDate()) ? date.value : null,
                photo_taken_at: photoContext ? photoContext.photo_taken_at : null,
            });
            if (id !== conversationId) return;
            usePlace(context, false, next);
        } catch (error) {
            if (id !== conversationId) return;
            console.error(error);
            addBotMessage("Sorry, that didn't work. Let's carry on without a location.");
            next();
        }
    });
    done.disabled = true;
    scrollToBottom();
}

// Flow 1: photo -> location (from the photo, or confirmed by the angler) -> identify species
//         -> species + regulations -> follow-up questions
photoInput.addEventListener('change', async () => {
    const file = photoInput.files[0];
    if (!file) return;

    showChat();
    addImageMessage(file);
    photo = file;
    croppedPhoto = null;
    cropAsked = false;

    const id = conversationId;
    setBusy(true);
    const typing = showTyping('Checking where it was caught...');
    let photoContext = null;
    try {
        photoContext = await locatePhoto(file);
    } catch (error) {
        console.error(error);   // no location service: ask instead
    } finally {
        typing.remove();
    }
    if (id !== conversationId) return;

    if (photoContext && photoContext.found) {
        // The photo's own GPS: no need to ask, identify right away
        usePlace(photoContext, true, () => identifyAndAnswer(file));
    } else {
        askWhere(photoContext, () => identifyAndAnswer(file));
    }
});

// Flow 2: skip the photo and chat directly
skipButton.addEventListener('click', () => {
    showChat();
    addBotMessage('Hi! Ask me anything about recreational fishing regulations. ' +
        "Tell me where you're fishing for the most accurate answer.");
    const card = addCard('');
    card.querySelector('p').remove();
    addButton(card, '📍 Set location', () => {
        closeCard(card);
        chooseFromList(null, () => setBusy(false));
    }, true);
});

chatForm.addEventListener('submit', (event) => {
    event.preventDefault();
    const text = chatText.value.trim();
    if (!text) return;
    chatText.value = '';
    addUserMessage(text);
    ask(text);
});

backButton.addEventListener('click', showStart);
