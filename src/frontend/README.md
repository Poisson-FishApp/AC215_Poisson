# Poisson Frontend

The Poisson web app: **React 18 + Vite**. Every backend call goes to the API service (`src/api-service`) through `src/api.js`.

The look is a golden-hour fishing scene. A warm sky with drifting clouds sits over the water's surface, with an angler's boat in silhouette whose line and hook run down into the water. Below are fish (one of them the logo's fish), light rays and kelp in deep blue water. The app sits on light frosted panels on top. The logo is the word "Poisson", with an orange fish in its first "o" and two bubbles cut through the second; the fish on its own is the chat avatar and the browser-tab icon. The accents are one orange family, from the sky's amber to the logo fish's orange (`base.css`). The editable source drawings for the logo and the background shapes are in `design/`. The layout adapts to the screen:

- **Wide screens (≥ 1000 px):** the catch panel (photo, species, confidence, location, date) and the chat sit side by side.
- **Narrow screens and phones:** one column, with the catch as a compact strip above the chat.

The background moves slowly (waves, clouds, a bobbing boat, fish crossing). It holds still for visitors whose system asks for reduced motion (*Reduce motion* on macOS/iOS, *Animation effects* off on Windows).

## Run it

From this folder:

```bash
sh docker-shell.sh
```

This runs `docker compose up --build frontend` from the root `docker-compose.yml`, which also starts the API and the services behind it. The Vite dev server is at http://localhost:8080. This folder is mounted, so edits reload in the browser.

To click through the UI **without the API**, run `VITE_USE_PLACEHOLDERS=true docker compose up --build frontend` from the repo root. Or, with Node 20 installed:

```bash
npm install
VITE_USE_PLACEHOLDERS=true npm run dev     # http://localhost:8080
npm test                                   # Vitest + Testing Library
npm run build                              # production bundle in dist/
```

## What it does

1. **Start screen:** **Upload a fish photo** (drag-and-drop on a computer, the camera on a phone) or **Ask a regulations question**.
2. **Where and when it was caught**, after a photo:
   - **The photo has GPS:** "Florida · caught Nov 8, 2026 (from your photo)", with **Change**.
   - **No GPS:** "Where did you catch it?" offers three choices:
     - **Use my current location.** It then asks "Did you catch it in Florida?". Near a boundary, such as state and federal waters, it offers both sides.
     - **Choose from a list.** States, federal waters with an optional landing state, outside US waters, and the date.
     - **Skip.**
   - The date comes from the photo if it has one. A photo older than a month gets a note that today's rules are shown.
   - "Use my current location" only appears on `https://` pages or `localhost`, because browsers don't share the device's location with plain `http://` pages.
3. **Crop:** if the detector finds a fish, it draws the box on the photo and asks "Is this the one you want identified?". The box can be dragged by its edges, corners or middle; with several fish in the photo, tapping another box chooses it. The confirmed crop (or the full photo) is what gets identified.
4. **Species:** identified with the confirmed location, so species found there are favoured. The catch panel shows the result:
   - **Confident:** the common and scientific names with a match bar, then a first answer with the species' regulations for that location.
   - **Not confident:** the top guesses with their percentages. Tapping one asks about its rules.
   - **No fish found:** it says so.
   - **Wrong species?** (or **None of these?**): the angler names the fish, with the other guesses as suggestions. The photo as classified, the prediction and the correction are sent as feedback (a labelled example), and the questions are then about the corrected species, starting with its regulations.
   - Changing the location afterwards (from the panel or the chat) identifies the fish again.
   - **More fish in the photo:** once the first is identified, "I also spotted another fish in this photo. Identify it too?" starts another catch from the detector's next box (the detector isn't asked again), with the same location.
5. **More fish:** add another photo during the chat, in any of these ways:
   - the photo button in the input bar
   - **Add another fish** in the catch panel
   - dragging a photo onto the chat, or pasting one into the input box

   The conversation continues. A new photo with GPS uses its own location; one without GPS keeps the last catch's location, with **Change**. The newest fish becomes the one the questions are about. To go back to an earlier fish, pick its thumbnail under **Your catches**, or tap its photo in the chat on a phone. **Start over** (or the logo) begins a new conversation.
6. **Chat:**
   - Answers render light Markdown (bold, lists).
   - Under each answer, its sources are folded to one line ("2 sources · Florida, Federal"); tapping it opens the linked list.
   - `[1]` citations are buttons that open the sources and highlight the matching one. At most two sit side by side.
   - A new answer too tall to fit is shown from its top, and the chat stays there while it's read; otherwise the chat follows the newest message.
   - Suggested questions appear above the input box.
   - The box grows as you type. Enter sends; Shift+Enter starts a new line. With a mouse or trackpad it's focused for the next question; on a touch screen it waits for a tap, so no keyboard opens uninvited.
   - On phones the catch panel is two short lines (photo, name and place; then **Wrong species?** and **+ Log**), so the chat gets most of the screen.
7. **Explore** (tab): an OpenStreetMap map (Leaflet, loaded only when the tab opens). Tap where you're fishing, **Use my location**, or choose a state or federal waters. The panel lists the species recorded there, regulated ones first, with search and filters (with rules only, nearby waters, fish or shellfish), 40 at a time. Near a boundary it offers the other side. **Rules** opens the chat with that place set and asks about that species.
8. **My log**: **Add to my log** in the catch panel saves a catch with a 320 px copy of the photo (if there is one), the place and the date: an identified fish, or one asked about from Explore. **Log a catch** enters one by hand, photo optional (from the gallery or the camera), and **Edit** changes any of them. The log lists them newest first with a note per catch (saved as you type, and right away if the page is hidden or closed), **Rules**, delete with undo, and **Download CSV**. It's kept in `localStorage`, so it stays in that browser on that device, with no account; up to 300 catches.
9. **Tabs and addresses**: **Identify**, **Explore** and **My log** are tabs, a pill beside the logo on wide screens and a bar along the bottom on phones (`components/Tabs.jsx`), which steps aside while the angler types so the chat keeps the room; **Identify** returns to the chat in progress, if there is one (**Start over** begins a new one), and **My log** shows how many catches are saved. Each view has its own address (`#/`, `#/chat`, `#/explore`, `#/log`; a hash, since the production server only serves files), so the browser's or phone's Back button returns to the previous view and a refresh keeps Explore (at the place picked last) or the log. A chat asked from Explore or the log is about that fish (the catch panel names it, the suggested questions are about it). A chat can't survive a refresh, so `#/chat` then shows the start screen.

**Loading and errors:**
- Long calls show animated "typing" dots with what is happening ("Identifying your fish…"), plus a light sweeping over the photo while it's identified.
- A failed answer has a **Try again** button.
- A failed identification says so, and the chat still works.
- Without the location service, it goes to the list or carries on without a location. Without the detector, it skips the crop step.
- Asking too many questions in a minute gets "You're asking questions faster than I can answer…".
- The input box takes up to 1,000 characters.

## Files

| File | Purpose |
|---|---|
| `index.html` | Page shell; loads `config.js`, then the app |
| `src/main.jsx`, `src/App.jsx` | Entry point; start screen or workspace (catch panel + chat) |
| `src/hooks/useConversation.js` | The conversation state and the photo → location → crop → species → chat flow; every catch in the conversation |
| `src/hooks/useMotion.js` | Background animation off when the system asks for reduced motion |
| `src/api.js` | **The only place that talks to the backend** (below) |
| `src/components/` | `Scene` (background), `Logo`, `StartScreen`, `PhotoPicker`, `CatchPanel` (with the species feedback form), `ChatPanel`, `Cards` (location, crop, more fish, guesses), `BoxEditor` (the adjustable box on the photo), `RichText`, `Icons` |
| `src/lib/` | `format.js` (names, dates, labels), `richText.js` (answer Markdown and citations) |
| `src/styles/` | `base.css` (palette, type, buttons), `scene.css` (background), `app.css` (layout, panels, chat) |
| `src/**/*.test.js(x)` | Vitest tests: helpers, and the app's flows against a mocked API |
| `public/config.js` | The API's URL when it isn't port 9000 of this host (Cloud Run), and the Google client ID that turns sign-in on; both empty in the repo |
| `public/favicon.svg` | The logo's fish |
| `design/` | Editable SVG drawings (Illustrator, Inkscape, Figma) of the logo (`wordmark.svg`, `fish-mark.svg`) and the background shapes. Not part of the build: after editing one, copy its paths into `src/components/Logo.jsx`, `Scene.jsx` or `public/favicon.svg` |
| `Dockerfile` | `dev` stage (compose: Vite dev server); default stage runs the tests, builds, and serves `dist/` with `http-server` (`serve.sh`, Cloud Run) |

Fonts (Fraunces for headings, Inter for text) are bundled from `@fontsource-variable`, so the app makes no calls to font CDNs.

## Backend

| Function in `src/api.js` | API endpoint | Sends | Gets |
|---|---|---|---|
| `detectFish(file)` | `POST /detect` | the photo | the detector's boxes (every fish, most confident first), or `enabled: false` |
| `sendFeedback({photo, predicted, correct, confidence, jurisdiction, model})` | `POST /feedback` | the photo as classified, the class key predicted, the angler's name for the species, and the context | `{stored, id}` |
| `identifyFish(file, location, crop)` | `POST /predict` | the photo (or crop), and `jurisdiction` unless the location is unknown or outside US waters | `{species, confidence, common_name, scientific_name, confirmed, rag_keys, tier, top_k}` (the CNN: only `{species, confidence}`, counted as confirmed) |
| `sendChatMessage({message, species, history, location, ragKeys})` | `POST /chat` | the question (`null` for the first answer after a photo), the species' display name and `rag_keys`, the last 20 messages, the location (`jurisdiction`, `kind`, `nearest_state`, `catch_date`) | `{answer, sources: [{state, title, section, link}]}`; on failure an `Error` with the HTTP `status` |
| `locatePhoto(file)` | `POST /locate/photo` | the **original** photo (resizing drops its GPS) and the device's date | a `LocationContext` |
| `locate(request)` | `POST /locate` | the device's GPS or a choice, optionally `catch_date`, `photo_taken_at` | a `LocationContext` |
| `getJurisdictions()` | `GET /jurisdictions` | | `{states, federal, outside}` |

A `LocationContext` says where and when the fish was caught. Its fields are in [`src/location-service/README.md`](../location-service/README.md). `[1]` in `answer` refers to `sources[0]`.

**The API's address** (`API_BASE_URL` in `src/api.js`) is the URL in `config.js`. If that is empty, it is port 9000 of the host the page was opened from, so the same build works at http://localhost:8080 and on a VM.

On Cloud Run, each service has its own address. The image's `serve.sh` writes the `API_BASE_URL` environment variable into `config.js` at startup (`deploy.sh frontend` sets it), so the bundle doesn't need rebuilding for another API.

**Sign-in.** When `config.js` sets `POISSON_GOOGLE_CLIENT_ID` (`serve.sh` writes it from `GOOGLE_CLIENT_ID`), the app opens on a sign-in screen with Google's "Sign in with Google" button (`components/SignInScreen.jsx`, `hooks/useAuth.js`). Google gives the page an ID token, valid for an hour; the app checks it with the API (`GET /me`), keeps it in `sessionStorage` (this tab only), sends it with every call, and shows the account with **Sign out** in the top bar. When it expires, or the API refuses it, the sign-in screen comes back with the reason. Signing out also starts a new conversation. Empty, as in the repo: no sign-in, as before.

The API must allow the page's origin (`ALLOWED_ORIGINS`). `deploy.sh frontend` adds the frontend's addresses.
