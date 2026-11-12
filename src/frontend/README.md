# Poisson Frontend

The Poisson web app: plain HTML, CSS and JavaScript, no build step. Adapted from https://github.com/dlops-io/cheese-app-v1/tree/main/src/frontend-simple

Talks to the API service in `src/api-service`. Photo identification goes through to the zero-shot identifier (`src/zero-shot-deploy`, or the CNN with `CLASSIFIER=cnn`), and the location of the catch to `src/location-service`. Chat answers come from the regulation documents, through the API to `rag-service` (`src/llm-rag`).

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
   - After a photo, it first works out **where and when the fish was caught**, then identifies it:
     - **The photo has GPS** (phones usually record it): it shows "📍 Florida · caught Nov 8, 2026 (from your photo)" with a **Change** button, and identifies the fish right away.
     - **No GPS:** it asks "Where did you catch it?" with three options:
       - **Use my current location:** the browser asks permission. It then asks "Did you catch it in Florida?" with the date, and with both options when the phone's location is close to a boundary (e.g. Florida state waters or federal waters).
       - **Choose from a list:** states, federal waters, or outside US waters, with the date. For federal waters it also asks, optionally, which state you'll land in.
       - **Skip:** carry on without a location.

       It identifies the fish once the location is settled.
     - **Changing the location afterwards** identifies the fish again and gives a new first answer (the classifier favours the species found there).
     - **Old photos:** the date comes from the photo if it has one, and a photo older than a month gets a note that today's rules are shown.
   - Then "Identifying your fish..." (sending the confirmed location, so the identifier favours the species found there), and then:
     - **Confident** (at least 70%): a first answer with the species, shown by its common name (e.g. "Largemouth bass"; the scientific name only for the few species without one), and its regulations for that location.
     - **Not confident** (`confirmed` false): "I can't confirm the species from this photo. It might be:" with the top guesses and their percentages, and no regulations. You can ask about one of them, or try a closer photo of the fish.
     - **No fish found:** it says so.
   - **If something is down:** if identification fails (e.g. the identifier is still loading), it says so and you can still ask questions. If the location service is down, the app goes straight to the list or carries on without a location.
   - After skipping: a welcome message, with a **📍 Set location** button.
   - **"Use my current location" only appears on `https://` pages or `localhost`:** browsers don't share the device's location with plain `http://` pages, such as a VM's IP address. There the list is offered instead, and photo GPS still works.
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
| `config.js` | The API's URL when it isn't port 9000 of this host (Cloud Run); empty in the repo |
| `Dockerfile`, `docker-shell.sh`, `serve.sh` | Serve the app with `http-server` in a container (service `frontend` in the root `docker-compose.yml`; `serve.sh` on Cloud Run) |

## Backend

Everything backend-related is in `api.js`, behind these functions:

| Function | API endpoint (`src/api-service`) | Request | Response |
|---|---|---|---|
| `identifyFish(file, location)` | `POST /predict` (form data: `file`, and `jurisdiction` unless the location is unknown or outside US waters) | the photo and the confirmed location | `{species, confidence, common_name, scientific_name, confirmed, rag_keys, tier, top_k}` (only `{species, confidence}` with the CNN, which counts as confirmed) |
| `sendChatMessage({message, species, history, location, ragKeys})` | `POST /chat` (JSON) | the question (`null` for the first answer after a photo), the identified species (its display name), the conversation so far, the confirmed location (`jurisdiction`, `kind`, `nearest_state`, `catch_date`), and the species' `rag_keys` for the regulations search | `{answer, sources: [{state, title, section, link}]}` |
| `locatePhoto(file)` | `POST /locate/photo` | the **original** photo (resizing it would drop its GPS) and the device's date | a `LocationContext` |
| `locate(request)` | `POST /locate` (JSON) | the device's GPS (`latitude`, `longitude`, `accuracy_m`) or a choice (`jurisdiction`, `nearest_state`), and optionally `catch_date`, `photo_taken_at` | a `LocationContext` |
| `getJurisdictions()` | `GET /jurisdictions` | | `{states, federal, outside}` for the list |

A `LocationContext` says where and when the fish was caught. Its fields are described in [`src/location-service/README.md`](../location-service/README.md).

`sources` is the same information `src/llm-rag/cli.py --chat` prints under "Sources", in citation order, so `[1]` in `answer` refers to `sources[0]`.

`API_BASE_URL` in `api.js` is the URL in `config.js` if it has one, otherwise port 9000 on the host the page was opened from, so the same files work at http://localhost:8080 and on a GCP VM (http://&lt;VM IP&gt;:8080). On Cloud Run, where each service has its own address, the image's default command (`serve.sh`) writes the `API_BASE_URL` environment variable into `config.js` at startup; `deploy.sh frontend` sets it to api-service's URL. The API must allow the page's origin through CORS (`ALLOWED_ORIGINS`; `deploy.sh frontend` adds the frontend's addresses).
