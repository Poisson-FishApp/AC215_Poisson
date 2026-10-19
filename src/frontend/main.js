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
let species = null;        // species identified from the photo, if any
let history = [];          // [{role: 'user' | 'bot', text}], sent with each question
let conversationId = 0;    // bumped on "back", so late replies from an old chat are dropped

// Screens
function showStart() {
    conversationId++;
    species = null;
    history = [];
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
        const reply = await sendChatMessage({ message, species, history });
        if (id !== conversationId) return;
        addBotMessage(reply.answer, reply.sources);
    } catch (error) {
        if (id !== conversationId) return;
        console.error(error);
        addBotMessage('Sorry, something went wrong. Please try again.');
    } finally {
        typing.remove();
        if (id === conversationId) setBusy(false);
    }
}

// Flow 1: photo -> identify species -> species + regulations -> follow-up questions
photoInput.addEventListener('change', async () => {
    const file = photoInput.files[0];
    if (!file) return;

    showChat();
    addImageMessage(file);

    const id = conversationId;
    setBusy(true);
    const typing = showTyping('Identifying your fish...');
    try {
        const result = await identifyFish(file);
        if (id !== conversationId) return;
        species = result.species;
    } catch (error) {
        if (id !== conversationId) return;
        console.error(error);
        addBotMessage("Sorry, I couldn't identify that fish. Try another photo, or ask me a question.");
        setBusy(false);
        return;
    } finally {
        typing.remove();
    }

    // First answer: species and its regulations (message null = no question typed)
    await ask(null);
});

// Flow 2: skip the photo and chat directly
skipButton.addEventListener('click', () => {
    showChat();
    addBotMessage('Hi! Ask me anything about recreational fishing regulations. ' +
        "Tell me which state you're fishing in for the most accurate answer.");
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
