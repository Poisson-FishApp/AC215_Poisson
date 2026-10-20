# Poisson Frontend

The Poisson web app: plain HTML, CSS and JavaScript, no build step. Adapted from https://github.com/dlops-io/cheese-app-v1/tree/main/src/frontend-simple

Talks to the API service in `src/api-service`. Photo identification goes through to the CNN; **chat answers are still placeholders** until the RAG pipeline is connected to the API.

## Run it

From this folder:

```bash
sh docker-shell.sh
```

This runs `docker compose up --build frontend` with the root `docker-compose.yml`: it builds a small `node:20-alpine` image with `http-server`, mounts this folder into it, and serves the app at http://localhost:8080. The API service (http://localhost:9000), the CNN server and ChromaDB start with it. Edits to the files show up when you reload the page. Stop it with Ctrl+C.

If the API isn't running, the app shows "Sorry, something went wrong". To click through without the API, set `USE_PLACEHOLDERS = true` in `api.js`.

Without Docker, any static file server works, e.g. `python -m http.server 8080` from this folder.

## What it does

1. **Start screen**
   - **Upload a fish photo**: opens the file picker (the camera on a phone).
   - **Skip, just ask a question**: goes straight to the chat.
2. **Chat screen**
   - After a photo: shows the photo, then "Identifying your fish...", then a first answer with the species and its regulations, and asks which state you're fishing in. If identification fails (e.g. the CNN server is still loading), it says so and you can still ask questions.
   - After skipping: a welcome message.
   - Either way, you can keep asking questions. Answers show a numbered **Sources** list with links, matching the `[1]` citations in the answer.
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
| `identifyFish(file)` | `POST /predict` (image as form data, field `file`) | the photo | `{species, confidence}` |
| `sendChatMessage({message, species, history})` | `POST /chat` (JSON) | the question (`null` for the first answer after a photo), the identified species, and the conversation so far | `{answer, sources: [{state, title, section, link}]}` |

`sources` is the same information `src/llm-rag/cli.py --chat` prints under "Sources", in citation order, so `[1]` in `answer` refers to `sources[0]`.

`API_BASE_URL` in `api.js` is port 9000 on the host the page was opened from, so the same files work at http://localhost:8080 and on a GCP VM (http://&lt;VM IP&gt;:8080). The API must allow that origin through CORS (`ALLOWED_ORIGINS`; see the api-service README).
