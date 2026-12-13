# Frontend

The Poisson web app, built with **React 18 + Vite**. Anglers upload a fish photo, confirm where and when it was caught, get the species and its regulations, ask follow-up questions, explore the species recorded in an area, and keep a catch log. Every backend call goes to the API service (`src/api-service`) through `src/api.js`.

## Running it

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

1. **Start screen:** **Upload a fish photo** (drag-and-drop on a computer; on a phone, the system's menu offers the photo library or the camera) or **Ask a regulations question**. Phones also get **Take a photo**, straight to the camera. Every other photo button (the chat's, the catch panel's, the log form's) offers the library and the camera too.
2. **Where and when it was caught**, after a photo:
   - **The photo has GPS:** "Florida · caught Nov 8, 2026 (from your photo)", with **Change**.
   - **No GPS, photo just taken, location allowed:** the phone's location is used without asking: "Florida · caught today (your current location)", with **Change** and **Ask me each time** (which turns this off on that device). Phone browsers hand web pages photos without GPS (a photo taken from the page never has it; iOS Safari and Android Chrome usually strip it from gallery photos), so this is how a phone photo gets its place. "Just taken" means within 30 minutes by the photo's EXIF time, or, without one, taken with **Take a photo**. The file's own time isn't used: an iPhone gives a photo picked from the library the time it was picked. A location near a boundary (another jurisdiction within the fix's uncertainty), outside US waters, or less precise than 2 km is confirmed first, as below. See `src/lib/deviceLocation.js`.
   - **No GPS otherwise** (an older photo, location not yet allowed, or turned off): "Where did you catch it?" offers **Use my current location** (then "Did you catch it in Florida?", offering both sides near a boundary such as state and federal waters), **Choose from a list** (states, federal waters with an optional landing state, outside US waters, and the date), or **Skip**. For a photo just taken, the current location comes first, with a note that once the browser's permission is given it'll be used on its own (or **Always use it for new photos**, if it was turned off).
   - The date comes from the photo if it has one. A photo older than a month gets a note that today's rules are shown.
   - The device's location is only offered on `https://` pages or `localhost`, because browsers don't share it with plain `http://` pages. On an iPhone, Safari may ask again in each session unless location is set to **Allow** for the site (Settings → Apps → Safari → Location).
3. **Crop:** if the detector finds a fish, it draws the box on the photo and asks "Is this the one you want identified?". The box can be dragged by its edges, corners or middle; with several fish, tapping another box chooses it. The confirmed crop (or the full photo) is what gets identified.
4. **Species:** identified with the confirmed location, so species found there are favoured. The catch panel shows:
   - **Confident:** the common and scientific names with a match bar, then a first answer with the species' regulations for that location.
   - **Not confident:** the top guesses with their percentages; tapping one asks about its rules.
   - **No fish found:** it says so.
   - **Wrong species?** (or **None of these?**): the angler names the fish. The photo, the prediction and the correction are sent as feedback, and the chat continues about the corrected species. The photo goes as a re-encoded copy, at most 2048 px, without its metadata (GPS, time, device; `src/lib/photo.js`); if the browser can't redraw it, nothing is sent.
   - Changing the location afterwards identifies the fish again. If the detector found more fish, "I also spotted another fish in this photo. Identify it too?" starts another catch from the next box.
5. **More fish:** another photo can be added during the chat (the photo button, **Add another fish**, or dragging or pasting a photo). The newest fish becomes the one the questions are about; earlier ones are under **Your catches**. **Start over** (or the logo) begins a new conversation.
6. **Chat:**
   - Answers render light Markdown (bold, lists). Under each answer its sources are folded to one line ("2 sources · Florida, Federal"); `[1]` citations are buttons that open the sources and highlight the matching one.
   - Suggested questions appear above the input box. Enter sends; Shift+Enter starts a new line.
   - On phones the catch panel shrinks to two short lines so the chat gets most of the screen.
7. **Explore** (tab): an OpenStreetMap map (Leaflet, loaded only when the tab opens). Tap where you're fishing, **Use my location**, or choose a state or federal waters. The panel lists the species recorded there, regulated ones first, with search and filters (with rules only, nearby waters, fish or shellfish), 40 at a time. Near a boundary it offers the other side. **Rules** opens the chat with that place set and asks about that species.
8. **My log** (tab): **Add to my log** (or **+ Log**) saves a catch with a 320 px copy of the photo, the place and the date; **Log a catch** enters one by hand, photo optional (a photo added fills in **Where**, if it isn't set, and the date: from its GPS, or from the phone's location for a photo just taken, as in step 2; **Use my location** fills it from the phone at any time; **Pick on map** opens a map where a tap drops the catch's pin, and **Where** becomes the waters it's in); **Edit** changes any of them. The log lists catches newest first, each with a note (saved as you type), **Rules**, delete with undo, and **Download CSV**; up to 300 catches. Signed out, it's kept in this browser's `localStorage`; signed in, it's kept in the angler's account through the API (`/log`), so it follows them to any device, and catches already in the browser can be imported once. Changes show at once and are undone if the server refuses them.
9. **Catch map** (My log → **Map**, `#/log/map`; `components/CatchMap.jsx`, loaded only when opened): a pin for every catch with a spot, which comes from the photo's GPS, the phone's location, or a pin placed by the angler (kept to 4 decimals, ~10 m, as `latitude`, `longitude`, `spotSource` on the entry, and in the CSV). Tapping a pin (or the catch's name in the list under the map) shows the catch with **Rules**, **Move pin** and **Remove pin**. **Move pin** makes the pin draggable, and a tap on the map moves it too; on **Save pin**, the spot is checked with `POST /locate`, and if it's in other waters (e.g. federal rather than state), the catch's **Where** changes with it, since that decides its regulations. Catches without a spot are listed under **Not on the map yet**, each with **Place on map**.
10. **Tabs and addresses:** **Identify**, **Explore** and **My log** are tabs (a pill beside the logo on wide screens, a bar along the bottom on phones). Each view has its own address (`#/`, `#/chat`, `#/explore`, `#/log`, `#/log/map`; a hash, since the production server only serves files), so Back returns to the previous view and a refresh keeps Explore or the log. A chat can't survive a refresh, so `#/chat` then shows the start screen.
11. **Sign-in** (when configured): see [Sign-in](#sign-in).

**Loading and errors:** long calls show "typing" dots with what is happening ("Identifying your fish…"). A failed answer has a **Try again** button; a failed identification says so and the chat still works. Without the location service it goes to the list or carries on without a location; without the detector it skips the crop step. Asking too many questions in a minute gets a polite message. The input box takes up to 1,000 characters.

**Look:** a golden-hour fishing scene (sky, boat, fish and kelp under the water) behind light frosted panels, with one orange accent family (`base.css`). Wide screens (≥ 1000 px) put the catch panel and the chat side by side; narrow screens use one column. The background animates slowly and holds still when the system asks for reduced motion. Fonts (Fraunces, Inter) are bundled from `@fontsource-variable`, so the app makes no calls to font CDNs.

## Files

| File | Purpose |
|---|---|
| `index.html` | Page shell; loads `config.js`, then the app |
| `src/main.jsx`, `src/App.jsx` | Entry point; tabs, start screen, workspace (catch panel + chat), Explore and the log |
| `src/api.js` | **The only place that talks to the backend** ([below](#backend)) |
| `src/hooks/useConversation.js` | The conversation state and the photo → location → crop → species → chat flow; every catch in the conversation |
| `src/hooks/useCatchLog.js`, `src/lib/catchLog.js` | The catch log: in the account through the API when signed in, else in `localStorage`; each catch's spot for the catch map, and the CSV |
| `src/lib/deviceLocation.js` | The phone's location for photos without GPS: permission, "just taken", when to confirm, the **Ask me each time** switch |
| `src/lib/photo.js` | A metadata-free copy of a photo (no GPS, time or device), sent with a species correction |
| `src/hooks/useAuth.js` | Sign-in state and the ID token |
| `src/hooks/useRoute.js` | The view in the address (`#/explore`, `#/log/map`, ...) |
| `src/hooks/useMotion.js` | Background animation off when the system asks for reduced motion |
| `src/components/` | `Scene` (background), `Logo`, `Tabs`, `StartScreen`, `PhotoPicker`, `CatchPanel` (with the species feedback form), `ChatPanel`, `Cards` (location, crop, more fish, guesses), `BoxEditor` (the adjustable box), `ExploreScreen`, `MapView` (the tap-to-pin map, also in the log form), `CatchMap` (My log's map), `LogScreen`, `SignInMenu`, `SignInScreen`, `GoogleButton`, `RichText`, `Icons` |
| `src/lib/` | `format.js` (names, dates, labels), `richText.js` (answer Markdown and citations), `catchLog.js`, `deviceLocation.js`, `photo.js` |
| `src/styles/` | `base.css` (palette, type, buttons), `scene.css` (background), `app.css` (layout, panels, chat) |
| `src/**/*.test.js(x)` | Vitest tests: helpers, hooks, and the app's flows against a mocked API (`src/test/`: stand-ins for location and the canvas) |
| `public/config.js` | The API's URL, the Google client ID and whether sign-in is required; all empty or off in the repo |
| `public/privacy.html` | The privacy policy |
| `public/favicon.svg` | The logo's fish |
| `design/` | Editable SVG drawings of the logo and background shapes. Not part of the build: after editing one, copy its paths into `src/components/Logo.jsx`, `Scene.jsx` or `public/favicon.svg` |
| `Dockerfile` | `dev` stage (compose: Vite dev server); default stage runs the tests, builds, and serves `dist/` with `http-server` (`serve.sh`) |

## Backend

| Function in `src/api.js` | API endpoint | Sends | Gets |
|---|---|---|---|
| `detectFish(file)` | `POST /detect` | the photo | the detector's boxes (every fish, most confident first), or `enabled: false` |
| `identifyFish(file, location, crop)` | `POST /predict` | the photo (or crop), and `jurisdiction` unless the location is unknown or outside US waters | `{species, confidence, common_name, scientific_name, confirmed, rag_keys, tier, top_k}` (the CNN: only `{species, confidence}`, counted as confirmed) |
| `sendFeedback({...})` | `POST /feedback` | a copy of the photo as classified, without its metadata (`lib/photo.js`), the class key predicted, the angler's name for the species, and the context | `{stored, id}` |
| `sendChatMessage({message, species, history, location, ragKeys})` | `POST /chat` | the question (`null` for the first answer after a photo), the species and its `rag_keys`, the last 20 messages, the location | `{answer, sources: [{state, title, section, link}]}`; on failure an `Error` with the HTTP `status` |
| `locatePhoto(file)` | `POST /locate/photo` | the **original** photo (resizing drops its GPS) and the device's date | a `LocationContext` |
| `locate(request)` | `POST /locate` | the device's GPS, a point tapped on a map, or a choice; optionally `catch_date`, `photo_taken_at` | a `LocationContext` |
| `getJurisdictions()` | `GET /jurisdictions` | | `{states, federal, outside}` |
| `getSpecies(jurisdiction)` | `GET /species` | a state, federal region or `none` | the species recorded there (Explore) |
| `getMe()` | `GET /me` | the ID token | the signed-in angler |
| `getLog`, `putLogEntry`, `patchLogEntry`, `deleteLogEntry`, `deleteLog`, `importLog` | `/log` endpoints | catch log entries (with their spot, if any) | the signed-in angler's log |

A `LocationContext` says where and when the fish was caught; its fields are in [`src/location-service/README.md`](../location-service/README.md). The endpoints are described in [`src/api-service/README.md`](../api-service/README.md#endpoints).

## Configuration

**The API's address** (`API_BASE_URL` in `src/api.js`) is the URL in `config.js`. If that is empty, it is port 9000 of the host the page was opened from, so the same build works at http://localhost:8080 and on a VM. In a deployment, the image's `serve.sh` writes `API_BASE_URL`, `GOOGLE_CLIENT_ID` and `SIGN_IN_REQUIRED` from its environment into `config.js` at startup, so the bundle doesn't need rebuilding. The API must allow the page's origin (`ALLOWED_ORIGINS`).

### Sign-in

With a Google client ID in `config.js` (`POISSON_GOOGLE_CLIENT_ID`), a **Sign in** button in the top bar opens Google's "Sign in with Google" (`components/SignInMenu.jsx`, `hooks/useAuth.js`). Signing in is optional: everything works signed out, and signing in keeps the catch log in the angler's account. With `POISSON_SIGN_IN_REQUIRED = true`, the app opens on a sign-in screen instead (`components/SignInScreen.jsx`).

Google gives the page an ID token, valid for an hour; the app checks it with the API (`GET /me`), keeps it in `sessionStorage` (this tab only), sends it with every call, and shows the account with **Sign out** in the top bar. When it expires or the API refuses it, the session ends and the reason is shown. Without a client ID, as in the repo, there is no sign-in. The server side is in [`src/api-service/README.md`](../api-service/README.md#sign-in).
