# Poisson Frontend (simple)

A clickable mock-up of the Poisson app: plain HTML, CSS and JavaScript, no build step. Adapted from https://github.com/dlops-io/cheese-app-v1/tree/main/src/frontend-simple

**Not connected to the CNN or the RAG pipeline yet.** Species and answers are placeholders.

## Run it

From this folder:

```bash
sh docker-shell.sh
```

This builds a small `node:20-alpine` image with `http-server`, mounts this folder into it, and serves the app at http://localhost:8080. Edits to the files show up when you reload the page. Stop it with Ctrl+C.

Without Docker, any static file server works, e.g. `python -m http.server 8080` from this folder.

## What it does

1. **Start screen**
   - **Upload a fish photo**: opens the file picker (the camera on a phone).
   - **Skip, just ask a question**: goes straight to the chat.
2. **Chat screen**
   - After a photo: shows the photo, then "Identifying your fish...", then a first answer with the species and its regulations, and asks which state you're fishing in.
   - After skipping: a welcome message.
   - Either way, you can keep asking questions. Answers show a numbered **Sources** list with links, matching the `[1]` citations from the RAG chat.
   - The **‹** button in the header goes back to the start screen and clears the conversation.

## Files

| File | Purpose |
|---|---|
| `index.html` | Page layout: header, start screen, chat screen |
| `styles.css` | Styles; colors follow the Poisson mockups (teal header and bot bubbles, cream logo) |
| `main.js` | Screen switching, messages, and the photo → species → chat flow |
| `api.js` | **The only place that talks to the backend.** Currently returns placeholders |
| `assets/fish-logo.svg` | Logo |
| `Dockerfile`, `docker-shell.sh` | Serve the app with `http-server` in a container |

## Connecting the backend

Everything backend-related is in `api.js`, behind two functions that already return the shapes the UI uses:

| Function | Future service | Request | Response |
|---|---|---|---|
| `identifyFish(file)` | CNN species classifier: `POST /predict` (image as form data, field `file`) | the photo | `{species, confidence}` |
| `sendChatMessage({message, species, history})` | llm-rag chat: `POST /chat` (JSON) | the question (`null` for the first answer after a photo), the identified species, and the conversation so far | `{answer, sources: [{state, title, section, link}]}` |

`sources` is the same information `src/llm-rag/cli.py --chat` prints under "Sources", in citation order, so `[1]` in `answer` refers to `sources[0]`. The real `/chat` endpoint can return the sources it cited, or all retrieved ones.

To switch over, build an API service with those two endpoints, then in `api.js` set `USE_PLACEHOLDERS = false` and `API_BASE_URL` to its address. The API service will need to allow requests from the frontend's origin (CORS) while they run on different ports.
