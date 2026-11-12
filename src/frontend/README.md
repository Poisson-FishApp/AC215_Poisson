# Poisson Frontend

The Poisson web app: plain HTML, CSS and JavaScript, no build step. Adapted from https://github.com/dlops-io/cheese-app-v1/tree/main/src/frontend-simple. Every backend call goes to the API service (`src/api-service`).

## Run it

From this folder:

```bash
sh docker-shell.sh
```

This runs `docker compose up --build frontend` from the root `docker-compose.yml`, which also starts the API and the services behind it, and serves the app at http://localhost:8080. This folder is mounted, so edits show up on reload. Without Docker, any static file server works (`python -m http.server 8080`); to click through without the API, set `USE_PLACEHOLDERS = true` in `api.js`.

## What it does

1. **Start screen:** **Upload a fish photo** (the camera on a phone) or **Skip, just ask a question**.
2. **Where and when it was caught**, after a photo:
   - **The photo has GPS:** "📍 Florida · caught Nov 8, 2026 (from your photo)", with a **Change** button.
   - **No GPS:** "Where did you catch it?" with **Use my current location** (then "Did you catch it in Florida?", offering both sides when the phone is near a boundary such as state and federal waters), **Choose from a list** (states, federal waters with an optional landing state, outside US waters, and the date) or **Skip**.
   - The date comes from the photo if it has one; a photo older than a month gets a note that today's rules are shown.
   - "Use my current location" only appears on `https://` pages or `localhost`, since browsers don't share the device's location with plain `http://` pages (e.g. a VM's IP address).
3. **Crop:** if the detector finds a fish, "I found a fish! Is this the one you want identified?" with the crop; the confirmed crop (or the full photo) is what gets identified.
4. **Species:** identified with the confirmed location, so species found there are favoured:
   - **Confident** (at least 70%): the species by its common name, and a first answer with its regulations for that location;
   - **Not confident:** "I can't confirm the species from this photo. It might be:" with the top guesses and their percentages;
   - **No fish found:** it says so.
   - Changing the location afterwards identifies the fish again.
5. **Chat:** answers with a numbered **Sources** list, linked, matching the `[1]` citations. After skipping, a **📍 Set location** button sets the location for the questions. The **‹** button starts over.

**When something is down:** a failed identification says so and the chat still works; without the location service it goes to the list or carries on without a location; without the detector it skips the crop step. Too many questions in a minute gets "You're asking questions faster than I can answer. Please wait a minute and try again." The chat box takes up to 1,000 characters.

## Files

| File | Purpose |
|---|---|
| `index.html`, `styles.css` | Layout (header, start screen, chat) and styles (Poisson mockup colors) |
| `main.js` | Screens, messages, and the photo → location → crop → species → chat flow |
| `api.js` | **The only place that talks to the backend** (below) |
| `config.js` | The API's URL when it isn't port 9000 of this host (Cloud Run); empty in the repo |
| `assets/fish-logo.svg` | Logo |
| `Dockerfile`, `docker-shell.sh`, `serve.sh` | Serve the app with `http-server` (compose service `frontend`; `serve.sh` on Cloud Run) |

## Backend

| Function in `api.js` | API endpoint | Sends | Gets |
|---|---|---|---|
| `detectFish(file)` | `POST /detect` | the photo | the detector's box, or `enabled: false` |
| `identifyFish(file, location)` | `POST /predict` | the photo (or crop), and `jurisdiction` unless the location is unknown or outside US waters | `{species, confidence, common_name, scientific_name, confirmed, rag_keys, tier, top_k}` (the CNN: only `{species, confidence}`, counted as confirmed) |
| `sendChatMessage({message, species, history, location, ragKeys})` | `POST /chat` | the question (`null` for the first answer after a photo), the species' display name and `rag_keys`, the last 20 messages, the location (`jurisdiction`, `kind`, `nearest_state`, `catch_date`) | `{answer, sources: [{state, title, section, link}]}`; on failure an `Error` with the HTTP `status` |
| `locatePhoto(file)` | `POST /locate/photo` | the **original** photo (resizing drops its GPS) and the device's date | a `LocationContext` |
| `locate(request)` | `POST /locate` | the device's GPS or a choice, optionally `catch_date`, `photo_taken_at` | a `LocationContext` |
| `getJurisdictions()` | `GET /jurisdictions` | | `{states, federal, outside}` |

A `LocationContext` says where and when the fish was caught; its fields are in [`src/location-service/README.md`](../location-service/README.md). `[1]` in `answer` refers to `sources[0]`.

**The API's address** (`API_BASE_URL` in `api.js`) is the URL in `config.js`, or else port 9000 of the host the page was opened from, so the same files work at http://localhost:8080 and on a VM. On Cloud Run, where each service has its own address, `serve.sh` writes the `API_BASE_URL` environment variable into `config.js` at startup (`deploy.sh frontend` sets it). The API must allow the page's origin (`ALLOWED_ORIGINS`; `deploy.sh frontend` adds the frontend's addresses).
