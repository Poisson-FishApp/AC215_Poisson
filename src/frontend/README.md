# Poisson Frontend (simple)

A clickable mock-up of the Poisson app: plain HTML, CSS and JavaScript, no build step. Adapted from https://github.com/dlops-io/cheese-app-v1/tree/main/src/frontend-simple

Talks to the API service in `src/api-service` (http://localhost:9000). **The API still returns placeholder species and answers**; the CNN and the RAG pipeline aren't connected to it yet.

## Run it

From this folder:

```bash
sh docker-shell.sh
```

This runs `docker compose up --build frontend` with the root `docker-compose.yml`: it builds a small `node:20-alpine` image with `http-server`, mounts this folder into it, and serves the app at http://localhost:8080. The API service (http://localhost:9000) and ChromaDB start with it. Edits to the files show up when you reload the page. Stop it with Ctrl+C.

If the API isn't running, the app shows "Sorry, something went wrong". To click through without the API, set `USE_PLACEHOLDERS = true` in `api.js`.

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
| `api.js` | **The only place that talks to the backend**: calls `POST /predict` and `POST /chat` on the API service |
| `assets/fish-logo.svg` | Logo |
| `Dockerfile`, `docker-shell.sh` | Serve the app with `http-server` in a container (service `frontend` in the root `docker-compose.yml`) |

## Backend

Everything backend-related is in `api.js`, behind two functions:

| Function | API endpoint (`src/api-service`) | Request | Response |
|---|---|---|---|
| `identifyFish(file)` | `POST /predict` (image as form data, field `file`); later backed by the CNN | the photo | `{species, confidence}` |
| `sendChatMessage({message, species, history})` | `POST /chat` (JSON); later backed by llm-rag | the question (`null` for the first answer after a photo), the identified species, and the conversation so far | `{answer, sources: [{state, title, section, link}]}` |

`sources` is the same information `src/llm-rag/cli.py --chat` prints under "Sources", in citation order, so `[1]` in `answer` refers to `sources[0]`. Once llm-rag is connected, `/chat` can return the sources it cited, or all retrieved ones.

`API_BASE_URL` in `api.js` sets where the API is. The API allows requests from this app's origin (http://localhost:8080) through CORS; if the frontend moves to another address, add it to the API's `ALLOWED_ORIGINS`.
