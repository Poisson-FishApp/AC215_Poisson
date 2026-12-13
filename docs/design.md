# Poisson: Application Design Document

**Authors:** Emily Weng, Katelyn Power, Adriana Manjon

Poisson helps recreational anglers decide what to do with a fish they've caught. The angler takes a photo;
the app identifies the species, works out where and when it was caught, and explains the fishing
regulations that apply there, citing the official documents. The angler can keep asking questions in a
chat ("What's the bag limit in Georgia?").

This document describes the application's user interface, architecture, data flow, runtime interactions,
API contract and code organization. Testing and CI are described in [testing.md](testing.md).

- [1. User interface](#1-user-interface)
- [2. Solution architecture](#2-solution-architecture)
- [3. Technical architecture](#3-technical-architecture)
- [4. Data flow](#4-data-flow)
- [5. Sequence diagrams](#5-sequence-diagrams)
- [6. API contract](#6-api-contract)
- [7. Code organization](#7-code-organization)
- [8. Security and privacy](#8-security-and-privacy)
- [9. Known limitations](#9-known-limitations)

---

## 1. User interface

### 1.1 Design goals

- **One task, few steps.** An angler on a boat or a dock, often on a phone, should get from photo to
  answer with as few decisions as possible: the location comes from the photo when it can, and the app only
  asks when it must.
- **Honest about uncertainty.** A confident identification names the species; a low-confidence one shows
  the top guesses instead of guessing. Answers cite their sources so the angler can check the rule.
- **Conversation, not forms.** Every step (location, crop, species, regulations) appears as a message in a
  chat, so follow-up questions continue naturally.
- **Works on any screen.** Two columns on wide screens (catch panel beside the chat), one column on phones.

### 1.2 Design iterations

**First working UI.** A single-column chat layout. The start screen offers the two entry points that
remain the core of the app: upload a photo, or skip and ask a question.

<img src="../screenshots/early_start.png" alt="First start screen" width="300">

**The photo flow with location, crop and chat.** Left to right: a photo without GPS gets "Where did
you catch it?" (use my current location, choose from a list, or skip); after choosing Georgia and the date,
the detector's crop is offered for confirmation; the classifier isn't confident, so it shows the top
guesses, and the angler's question gets a cited answer from Georgia's regulations.

<p>
  <img src="../screenshots/early_location.png" alt="Where did you catch it?" width="32%">
  <img src="../screenshots/early_crop.png" alt="Location chosen, crop confirmation" width="32%">
  <img src="../screenshots/early_answer.png" alt="Top guesses and a cited answer" width="32%">
</p>

**Visual direction.** The final design is a fishing scene: an illustrated sky, water,
boat and fish behind frosted panels, with an orange accent family and the "Poisson" wordmark. The showcase
image:

![Poisson showcase](../screenshots/Poisson.png)

### 1.3 Current screens

**Start screen**

![Start screen](../screenshots/01_start.png)

**Location step**

![Location step](../screenshots/02_location.png)

**Crop confirmation**

![Crop confirmation](../screenshots/03_crop.png)

**Identification and first answer (wide screen)**

![Result, wide screen](../screenshots/04_result_desktop.png)

**Low-confidence result**

![Top guesses](../screenshots/05_guesses.png)

**Follow-up question with citations**

![Chat with citations](../screenshots/06_chat_citations.png)

**Phone layout**

<img src="../screenshots/07_mobile.png" alt="Phone layout" width="300">

### 1.4 Primary user flows

**Flow 1: identify a catch and learn its rules** (the main flow).

```mermaid
flowchart TD
    A["Start screen"] -->|Upload a fish photo| B["Photo sent to /locate/photo"]
    B --> C{"GPS in the photo?"}
    C -->|yes| D["Location shown with its date<br/>(Change is available)"]
    C -->|"no, photo just taken,<br/>location allowed"| J["Device GPS -> /locate<br/>used as is, unless near a boundary"]
    J -->|clear| D
    J -->|near a boundary or coarse| F
    C -->|no, otherwise| E{"Where did you catch it?"}
    E -->|Use my current location| F["Device GPS -> /locate<br/>Did you catch it in Florida?"]
    E -->|Choose from a list| G["/jurisdictions -> state, federal waters<br/>or outside US waters, and the date"]
    E -->|Skip| H["No location"]
    F --> I
    G --> I
    D --> I
    H --> I
    I["/detect: auto-crop preview"] --> J{"Fish found?"}
    J -->|yes| K["Is this the one you want identified?"]
    J -->|no / detector off| L["Use the full photo"]
    K -->|confirm or use full photo| M
    L --> M
    M["/predict with the jurisdiction"] --> N{"Confident?"}
    N -->|yes| O["Species, scientific name, match bar"]
    N -->|no| P["Top guesses: tap one"]
    O --> Q["/chat: first answer about this species' rules here,<br/>with numbered sources"]
    P --> Q
    Q --> R["Follow-up questions in the chat"]
    R --> R
```

| Step | Screen | What the angler sees and does | API calls |
|---|---|---|---|
| 1 | Start | Chooses **Upload a fish photo** (the photo library or the camera on a phone, drag-and-drop on a computer), or **Take a photo** on a phone | |
| 2 | Location | With GPS in the photo: the place and date, with **Change**. Without GPS (the usual case for a phone photo: browsers strip it), a photo taken in the last 30 minutes (by its EXIF date, or taken with **Take a photo**) uses the phone's location once the angler has allowed it, with **Change** and **Ask me each time**. Otherwise: *use my current location*, *choose from a list* or *skip*. Near a boundary (state vs. federal waters), both sides are offered | `POST /locate/photo`; then `POST /locate` (device GPS or the choice); `GET /jurisdictions` for the list |
| 3 | Crop | The photo with the detector's box drawn on it: drag its edges to adjust, tap another fish if several were found, then confirm, or use the full photo. Skipped when no fish is found or the detector is off | `POST /detect` (once per photo) |
| 4 | Species | Confident: the common and scientific names and a match bar. Not confident: the top guesses with percentages. Changing the location later identifies the fish again. **Wrong species?** lets the angler name the fish: the photo and correction are kept as a labelled example, and the questions switch to that species. With more fish in the photo, "identify the next one too?" starts another catch from the next box | `POST /predict` (photo + jurisdiction); `POST /feedback` |
| 5 | First answer | A short, fixed shape: whether the fish can be kept, its size and bag limits and season for that place and date, each with a `[1]`-style citation, and the sources folded to one line | `POST /chat` with no message, the species, its `rag_keys` and the location |
| 6 | Chat | Follow-up questions; suggested questions above the input box; another photo can be added at any time and becomes the fish the questions are about | `POST /chat` with the message and history |

**Flow 2: ask a question without a photo.** From the start screen, **Ask a regulations question** opens
the chat directly; the angler types a question ("What's the red snapper season in Alabama federal waters?")
and the regulations assistant answers from the documents of the state named in the question (`POST /chat`).

**Flow 3: several fish in one trip.** During the chat the angler adds another photo (the photo button,
**Add another fish**, drag-and-drop or paste). It runs steps 2–5 again and keeps the conversation; a photo
without GPS uses the phone's location if it was just taken (and location is allowed), else reuses the last
catch's location. Earlier fish stay under **Your catches**.

**Flow 4: explore a place.** The **Explore** tab shows an OpenStreetMap map. The angler taps where they're fishing, uses the phone's location, or picks a state or federal waters from a list (`POST /locate`). The panel lists the species recorded there, from the same per-jurisdiction tiers the classifier weighs by (`GET /species`): those with regulations first, searchable, with shellfish and nearby waters as filters. **Rules** on a species opens the chat with that place set and its regulations asked.

**Flow 5: the catch log.** **Add to my log** in the catch panel saves the fish (identified from a photo, or asked about from Explore) with a small copy of the photo, the place and the date; **Log a catch** on the log screen enters one by hand, photo optional. **My log** lists every logged catch with a note (saved as you type), **Rules** to ask about it again (a chat about that fish, with a button back to the log), edit, delete with undo, and a CSV download. Identify, Explore and My log are tabs (beside the logo on wide screens, along the bottom on phones), and each view has its own address (`#/explore`, `#/log`, ...), so Back moves between them. Signed out, the log lives in the browser's `localStorage` and stays on that device; signed in with Google, it is kept in the angler's account (Firestore, through `/log`) and follows them to any device. Catches logged before signing in can be added to the account, and a catch can be logged straight from the identify chat, as identified or as one of the guesses. **Map** (`#/log/map`) shows each catch's spot (from the photo's GPS, the phone's location, or a pin the angler places, kept to ~10 m) as a pin; a pin can be moved (dragged, or the map tapped) or removed, and a moved pin re-checks which waters it's in (`POST /locate`), updating the catch's place, since that decides its regulations. The log form's **Pick on map** places the pin when logging by hand, and fills in **Where** from it.

**When something goes wrong,** the flow degrades instead of stopping: without the location service it goes
to the list or carries on without a location; without the detector it skips the crop; a failed
identification still leaves the chat working; a failed answer offers **Try again**; asking too fast gets a
polite rate-limit message.

---

## 2. Solution architecture

Poisson is a set of small containerized services behind a single API. The browser talks only to the API;
the API forwards each request to the service that answers it. Offline pipelines build the models and indexes
those services load at startup.

```mermaid
flowchart LR
    user(["Angler's browser"])

    subgraph app["Application (GKE in production; docker compose locally)"]
        fe["frontend<br/>React + Vite"]
        api["api-service<br/>FastAPI gateway"]
        loc["location-service<br/>jurisdiction + catch date"]
        det["detector-service<br/>YOLO fish detector (ONNX)"]
        zs["zero-shot-deploy<br/>BioCLIP 2 classifier"]
        rag["rag-service<br/>retrieval + Gemini answers"]
    end

    subgraph data["Storage (Google Cloud Storage, versioned with DVC)"]
        b1[("gs://poisson-app<br/>zero-shot releases, BioCLIP 2 weights,<br/>detector models, datasets")]
        b2[("gs://rag-regulation-docs<br/>regulation documents, species lists,<br/>published ChromaDB indexes")]
    end

    subgraph pipelines["Offline pipelines (containers)"]
        p1["llm-rag pipeline<br/>download -> chunk -> species tags -> embed -> index"]
        p2["zero-shot pipeline<br/>classes + location tiers -> release"]
        p3["fish-detection<br/>Vertex AI pipeline -> ONNX detector"]
    end

    vertex["Vertex AI<br/>Gemini + embeddings"]
    sources["eCFR Title 50, state agency sites,<br/>GBIF, FishBase, iNaturalist"]
    wandb["Weights & Biases"]

    user -->|HTTPS| fe
    user -->|"HTTPS (fetch)"| api
    api --> loc
    api --> det
    api --> zs
    api --> rag
    rag --> vertex
    loc -.->|boundaries at startup| b1
    zs -.->|release + weights at startup| b1
    det -.->|model at startup| b1
    rag -.->|index + species lists at startup| b2

    sources --> p1
    sources --> p2
    sources --> p3
    p1 --> vertex
    p1 --> b2
    p2 --> b1
    p3 --> b1
    p3 --> wandb
```

| Component | Responsibility | Talks to |
|---|---|---|
| **frontend** | The web app: Identify (photo → location → crop → species → chat with citations), Explore (species map) and My log tabs; optional Google sign-in | api-service only (`src/api.js`) |
| **api-service** | The single public entry point: validates input, verifies sign-in tokens, applies size and rate limits, forwards to the right service, maps errors, logs each request; stores signed-in anglers' catch logs | All four backend services, Firestore |
| **location-service** | The jurisdiction (state, federal-waters region, or outside US waters) and catch date, from the photo's EXIF GPS, the device's GPS or the angler's choice | Loads boundaries from the zero-shot release |
| **detector-service** | Finds the fish in the photo and returns a crop box, for the confirm-crop step | Loads the ONNX detector from GCS |
| **zero-shot-deploy** | Identifies the species among ~1,970 classes, weighting species by how common they are where the fish was caught | Loads the release (classes, text features) and BioCLIP 2 weights from GCS |
| **rag-service** | Answers regulation questions: retrieves chunks filtered by state and species, prompts Gemini, returns the answer with only the cited sources | ChromaDB index (embedded), Vertex AI |
| **llm-rag pipeline** | Downloads federal and state regulations, chunks them, tags species, embeds them and publishes the index | eCFR, agency sites, Vertex AI, GCS |
| **zero-shot pipeline** | Builds the classes from the regulations' species and GBIF records near anglers, the location tiers and the jurisdiction boundaries; evaluates; publishes releases (locally or as a Vertex AI pipeline) | GBIF, FishBase, ITIS, Vertex AI Pipelines, GCS |
| **fish-detection** | Trains the YOLO detector on FishNet plus pseudo-labelled iNaturalist photos as a Vertex AI pipeline; exports ONNX | Vertex AI Pipelines, W&B, GCS |
| **deployment** | Pulumi stacks and Kubernetes YAML for the GKE cluster; the model registry and deployment gate | GKE, Artifact Registry, Vertex AI Model Registry |
| **CNN (alternative classifier)** | The earlier classifier: image-preprocessing → cnn-training → cnn-deploy; switchable with `CLASSIFIER=cnn` | GCS, W&B |

---

## 3. Technical architecture

### 3.1 Technology stack

| Layer | Technologies |
|---|---|
| Frontend | React 18, Vite 5, plain CSS (custom properties), Fontsource fonts; served by `http-server` in production |
| API and services | Python 3.12, FastAPI, Pydantic v2, Uvicorn, httpx (async calls between services), uv (dependencies and lockfiles) |
| Fish identification | BioCLIP 2 (open_clip, PyTorch) zero-shot classifier; pre-computed text features per release; CPU image for Cloud Run, GPU image for VMs |
| Fish detection | YOLO11n (Ultralytics) fine-tuned on FishNet + iNaturalist pseudo-labelled with YOLO-World (YOLOv8); served with ONNX Runtime (CPU) |
| Location | Shapely point-in-polygon over state waters and federal fishery regions; Pillow + pillow-heif for EXIF (JPEG, HEIC) |
| Regulations RAG | Gemini (`gemini-3.1-flash-lite`) on Vertex AI for answers and species extraction; `gemini-embedding-001` (256 dimensions); ChromaDB 1.1 (server locally, embedded in production); LangChain text splitters; PyMuPDF, trafilatura |
| Data and versioning | Google Cloud Storage; DVC with GCS remotes; Git tags per data version |
| ML workflow | Vertex AI Pipelines (detector training, identifier evaluation), Vertex AI Model Registry, Weights & Biases (experiment tracking) |
| Containers and deployment | Docker (multi-stage builds), Docker Compose (local and VM), Pulumi, GKE (Kubernetes, Gateway API, Workload Identity, HPA), Artifact Registry; Cloud Run as an alternative target |
| Users | Google Identity Services (sign-in), Firestore (catch logs) |
| Observability | Structured JSON logs to Cloud Logging, Error Reporting, GKE / Cloud Run metrics |
| CI/CD | GitHub Actions: CI on every push and PR, deploy on merge to `main`, retraining and model promotion |
| Quality | pytest, pytest-cov, Vitest, Testing Library, Ruff, ESLint, pre-commit, GitHub Actions |

### 3.2 Deployment views

| | Local / VM (`docker-compose.yml`) | Production (GKE, `src/deployment`) | Alternative (Cloud Run, `deploy.sh`) | CI (`docker-compose.ci.yml`) |
|---|---|---|---|---|
| Address | http://localhost:8080 | https://poisson.lol: a GKE Gateway sends `/api/*` to the API, the rest to the frontend | Separate frontend and API URLs | http://localhost:8080 |
| Frontend | Vite dev server, hot reload | Built bundle on `http-server`, 2 pods | Built bundle, public | Built bundle |
| API | http://localhost:9000, auto-reload | 2–6 pods (HorizontalPodAutoscaler on CPU) | Public, 1 CPU / 512 MiB | http://localhost:9000 |
| Model services | Containers on ports 8001–8005; zero-shot on CPU (GPU on a VM) | One or more pods each, always running (no cold starts), cluster-internal | Private services, scale to zero | One stand-in server |
| Regulation index | ChromaDB server container (port 8000) | Embedded: downloaded from GCS at startup, pinned by `RAG_INDEX` | Same | Stand-in |
| Credentials | Key files in `../secrets` | Workload Identity: each pod acts as its own Google service account | Service accounts; API → services with Google ID tokens | None |

Ports locally: frontend 8080, api-service 9000, ChromaDB 8000, cnn-deploy 8001, zero-shot-deploy 8002,
location-service 8003, detector-service 8004, rag-service 8005.

The cluster, its scaling and its costs are described in [src/deployment](../src/deployment/README.md).
The same services also deploy to Cloud Run:

![Cloud Run Services](../screenshots/cloud_run_services.png)

### 3.3 Design patterns and decisions

| Pattern | Where | Why |
|---|---|---|
| **API gateway / backend for frontend** | api-service | One public origin for the browser (one CORS policy, one place for limits, auth and logging); the model services stay private and can change without touching the frontend |
| **Microservices, one container per concern** | `src/*` | Each service has its own dependencies (BioCLIP's PyTorch vs. ONNX Runtime vs. Shapely), resources and scaling; a slow or failed service doesn't take the others down |
| **Stateless services, scale to zero** | Cloud Run, GKE | No server-side session: the frontend holds the conversation and sends the history with each question, and the sign-in token is the session; any instance can answer any request. The one thing kept per person is their catch log, in Firestore, not in any instance |
| **Immutable, pinned artifacts** | zero-shot releases, RAG indexes | Pipelines publish timestamped releases with metadata (model revision, data version, commit); services load a pinned one at startup and refuse mismatched versions, so deploys are reproducible and roll back by changing a name |
| **Versioned data (DVC + Git tags)** | documents, species lists, GBIF/geo data, image datasets | Every model and index can be traced to the exact data it was built from |
| **Retrieval-augmented generation** | rag-service | Answers come from official documents, filtered by jurisdiction and species and cited, instead of the LLM's memory |
| **Zero-shot classification with a location prior** | zero-shot-deploy | No training data needed per species, so classes follow where anglers fish; the jurisdiction re-weights (never removes) species by how likely they are there |
| **Graceful degradation** | api-service, frontend | An unreachable detector disables the crop step; no location service sends the angler to the list; a failed identification leaves the chat working; a correction that can't be stored is still logged |
| **Feedback loop** | api-service (`feedback.py`), frontend | "Wrong species?" stores the photo as classified with the prediction and the angler's correction (`FEEDBACK_DIR`, optionally a bucket): human-labelled examples the models can be scored against, collected from real use |
| **Service-to-service authentication** | `api/service_auth.py` | On Cloud Run every call to a private service carries a Google ID token for that service; nothing is reachable from the internet except the frontend and API |
| **Configuration through environment** | every service | The same image runs locally, on a VM and on Cloud Run; URLs, releases, limits and switches (`CLASSIFIER`, `DETECTOR_ENABLED`) are environment variables |
| **Structured logging** | `api/monitoring.py` | One JSON entry per request with downstream calls, latency and model version, searchable in Cloud Logging, without the question's text or the caller's IP |
| **Multi-stage Docker builds** | Dockerfiles | Separate dev, test and production stages from one file: the test stage adds pytest; production stays small |
| **Single API module and a state hook in the frontend** | `src/api.js`, `src/hooks/useConversation.js` | All network calls in one place (easy to mock in tests); the conversation's state machine in one hook, separate from the presentational components |

---

## 4. Data flow

End to end, data moves through four stages: **ingestion** of public sources, **preprocessing** into
versioned datasets, **models and indexes** built offline and loaded by the services, and the **runtime path**
from the browser through the API to those services and back.

```mermaid
flowchart LR
    subgraph ingest["1. Ingestion"]
        i1["eCFR Title 50<br/>+ 198 state and regional documents"]
        i2["GBIF occurrence lists<br/>FishBase, ITIS"]
        i3["Census + Natural Earth maps<br/>federal fishery regions"]
        i4["FishNet, iNaturalist photos"]
    end

    subgraph prep["2. Preprocessing (versioned with DVC)"]
        r1["Chunks (~1,600 chars)<br/>+ species tags (Gemini, resolved via ITIS)"]
        z1["classes.csv: ~1,970 species<br/>home / nearby states"]
        z2["jurisdictions.geojson<br/>state waters + federal regions"]
        d1["YOLO dataset<br/>+ pseudo-labels (YOLO-World)"]
    end

    subgraph models["3. Models and indexes (published to GCS)"]
        r2["Embeddings (gemini-embedding-001)<br/>-> ChromaDB index_&lt;timestamp&gt;"]
        z3["Zero-shot release_&lt;timestamp&gt;<br/>BioCLIP 2 text features + classes + boundaries"]
        d2["Detector best.onnx"]
    end

    subgraph runtime["4. Runtime"]
        s1["rag-service"]
        s2["zero-shot-deploy"]
        s3["location-service"]
        s4["detector-service"]
        api["api-service"]
        fe["frontend"]
    end

    i1 --> r1 --> r2 --> s1
    i2 --> z1 --> z3 --> s2
    i3 --> z2 --> z3
    z3 --> s3
    i4 --> d1 --> d2 --> s4
    r1 -. "species keys" .-> z1
    s1 --> api
    s2 --> api
    s3 --> api
    s4 --> api
    api <--> fe
```

| Stage | Regulations (RAG) | Species identification | Location | Fish detection |
|---|---|---|---|---|
| **Ingestion** | `cli.py --download`: eCFR Title 50 sections and state documents into `gs://rag-regulation-docs/docs/`; the discovery agent proposes new documents for review | GBIF species lists per state and federal region; FishBase lengths and names; ITIS lineage | Census state outlines, Natural Earth land and lakes, federal fishery regions | FishNet boxes; iNaturalist photos |
| **Preprocessing** | Chunking by section; Gemini lists the species each chunk names, resolved against ITIS into a versioned species list; chunks tagged with the classifier's class keys | Classes = the regulations' species + species GBIF records near anglers, with home and nearby jurisdictions | State waters (3 or 9 nm) and federal regions as one GeoJSON | Pseudo-labelling iNaturalist photos with YOLO-World; train/val split |
| **Model / index** | Embeddings → ChromaDB; `--publish-index` uploads `index_<timestamp>` | BioCLIP 2 text features for every class; `--publish` uploads `release_<timestamp>` | Boundaries ship inside the zero-shot release | YOLO11n training on Vertex AI (W&B tracked) → ONNX |
| **Runtime** | rag-service loads the pinned index; per question: filter by state and species → retrieve 10 chunks → Gemini → answer with cited sources | zero-shot-deploy loads the pinned release; per photo: image embedding vs. class text features, re-weighted by jurisdiction tier | location-service loads the boundaries; per request: EXIF GPS / device GPS / choice → `LocationContext` | detector-service loads the model; per photo: letterbox → ONNX → every fish box (duplicates merged, at most 5) + margin |

**At runtime, one photo's data path:** the original photo (with EXIF) goes from the browser to the API,
which sends it to location-service (GPS and date → jurisdiction and catch date) and detector-service (crop
box). The browser crops locally if the angler confirms, and sends the crop with the jurisdiction to
`/predict`; the API forwards it to zero-shot-deploy (species, confidence, `rag_keys`). The browser then sends
the species, its `rag_keys`, the location and the conversation to `/chat`; the API forwards them to
rag-service, which returns the answer and its sources. The photo, location and conversation live only in
the browser session; the one exception is a species correction ("Wrong species?"), whose photo and labels
the angler sends to `/feedback` to be kept.

---

## 5. Sequence diagrams

### 5.1 Photo to first answer (Flow 1)

```mermaid
sequenceDiagram
    autonumber
    actor A as Angler
    participant FE as frontend
    participant API as api-service
    participant LOC as location-service
    participant DET as detector-service
    participant ZS as zero-shot-deploy
    participant RAG as rag-service
    participant G as Gemini (Vertex AI)

    A->>FE: Upload a fish photo
    FE->>API: POST /locate/photo (file, client_date)
    API->>LOC: POST /locate/photo
    LOC-->>API: LocationContext {found: true, jurisdiction: "Florida", catch_date}
    API-->>FE: LocationContext
    FE-->>A: "Florida · caught Nov 8 (from your photo)"

    FE->>API: POST /detect (file)
    API->>DET: POST /detect
    DET-->>API: {found: true, boxes, box, confidence}
    API-->>FE: Detection
    FE-->>A: "Is this the one you want identified?"
    A->>FE: Confirm crop
    Note over FE: Crops the photo in the browser

    FE->>API: POST /predict?crop=false (cropped file, jurisdiction=Florida)
    API->>ZS: POST /predict?state=Florida
    ZS-->>API: {species: "dolphin", confidence: 0.82, confirmed: true, rag_keys, top_k}
    API-->>FE: Prediction
    FE-->>A: Species card (common + scientific name, match bar)

    FE->>API: POST /chat {message: null, species, rag_keys, location}
    Note over API: Size limits (422), rate limit (429)
    API->>RAG: POST /chat {question: null, species, rag_keys, location, history: []}
    RAG->>RAG: Filter chunks by Florida + federal and species tags, retrieve top 10
    RAG->>G: Prompt (knowledgebase entries, location, catch date, first-answer format)
    G-->>RAG: Answer citing entries
    RAG-->>API: {answer, sources (cited only, renumbered)}
    API-->>FE: ChatResponse
    FE-->>A: First answer with [1] citations and Sources
```

### 5.2 Follow-up question

```mermaid
sequenceDiagram
    autonumber
    actor A as Angler
    participant FE as frontend
    participant API as api-service
    participant RAG as rag-service
    participant G as Gemini (Vertex AI)

    A->>FE: "What about in Georgia?"
    FE->>API: POST /chat {message, species, rag_keys, location, history (last 20 turns)}
    API->>API: Validate sizes, count rate limit, log request (no question text)
    API->>RAG: POST /chat (forwarded, with an ID token on Cloud Run)
    RAG->>RAG: State named in the question wins over the location -> Georgia + federal
    RAG->>G: Prompt with the last 6 turns and the new entries
    G-->>RAG: Answer
    RAG-->>API: {answer, sources}
    API-->>FE: 200 ChatResponse
    FE-->>A: Answer with citations

    alt rag-service unreachable
        API-->>FE: 503 "The regulations assistant is not available right now"
        FE-->>A: Error message with Try again
    else too many questions this minute
        API-->>FE: 429 with Retry-After
        FE-->>A: "You're asking questions faster than I can answer..."
    end
```

---

## 6. API contract

The API is the only public backend. Its OpenAPI specification is generated by FastAPI and served at
`/docs` (interactive) and `/openapi.json`: http://localhost:9000/docs locally, `$API/docs` on Cloud Run.
Full field descriptions: [src/api-service/README.md](../src/api-service/README.md).

### 6.1 Public endpoints (api-service)

| Method | Path | Request | Response (200) | Errors |
|---|---|---|---|---|
| `GET` | `/health` | | `{"status": "ok"}` | |
| `GET` | `/me` | | `{signed_in, id?, email?, name?, picture?}` | `401` no or bad token; `403` account not allowed |
| `GET`, `PUT`, `PATCH`, `DELETE` | `/log`, `/log/{id}` | JSON entry (PUT), changed fields (PATCH); optional spot: `latitude`, `longitude` (both or neither, rounded to 4 decimals), `spotSource` (`photo`, `phone`, `pin`) | `{entries}`; the entry; `{deleted}` | `401` signed out (`400` when sign-in is off); `404` not yours or gone; `409` 300 catches; `422` invalid; `503` Firestore unavailable |
| `POST` | `/log/import` | JSON `{entries}` | `{imported}` (existing ids skipped) | as above |
| `POST` | `/locate/photo` | multipart: `file` (original photo), `client_date?` (`YYYY-MM-DD`) | `LocationContext` | `400` not an image / empty; `503` location service down |
| `POST` | `/locate` | JSON: `{latitude, longitude, accuracy_m?}` **or** `{jurisdiction, nearest_state?}`; optional `catch_date`, `photo_taken_at`, `client_date` | `LocationContext` | `400` unknown jurisdiction or bad date; `422` impossible coordinates or both/neither kind; `503` |
| `GET` | `/jurisdictions` | | `{"states": [51], "federal": [7], "outside": "Outside US waters"}` | `503` |
| `GET` | `/species` | query `jurisdiction` | `{jurisdiction, label, home: [...], nearby: [...]}`, each `{species, common_name, scientific_name, kind, rag_keys, regulated}`, regulated first | `400` unknown jurisdiction; `422` missing; `503` |
| `POST` | `/detect` | multipart: `file` | `{enabled, found, width, height, box?: [x1, y1, x2, y2], confidence?, boxes: [{box, confidence}]}` (every fish, most confident first; `box` is the first) | `400` not an image; detector down → `200 {enabled: false}` |
| `POST` | `/feedback` | multipart: `file` (the photo as classified), `correct` (the angler's species name), `predicted?`, `confidence?`, `jurisdiction?`, `model?`, `note?` | `{stored, id}` | `400` not an image / empty; `422` over the size limits; `429` rate limit |
| `POST` | `/predict` | multipart: `file`, `jurisdiction?`; query `crop` (bool) | `{species, confidence, common_name, scientific_name, confirmed, rag_keys, tier, top_k: [...], model}` | `400` not an image / unknown jurisdiction; `502` identifier error; `503` identifier unavailable or slower than 180 s |
| `POST` | `/chat` | JSON: `{message: str \| null, species?, rag_keys: [str], history: [{role: "user" \| "bot", text}], location?: {jurisdiction, kind, nearest_state?, catch_date?}}` | `{answer, sources: [{state, title, section, link}]}` | `400` neither message nor species; `422` over the size limits; `429` rate limit (`Retry-After`); `502` Gemini failed; `503` rag-service or index unavailable |

**`LocationContext`** (from location-service, passed through unchanged):

```json
{
  "found": true, "jurisdiction": "Federal - Gulf", "kind": "federal", "nearest_state": "Florida",
  "label": "Federal waters (Gulf), off Florida", "latitude": 27.98, "longitude": -83.6, "accuracy_m": 15.0,
  "alternatives": [], "catch_date": "2026-11-08", "date_source": "photo",
  "photo_taken_at": "2026-11-08T07:15:00-05:00", "photo_age_days": 1, "source": "photo",
  "needs_confirmation": false, "release": "release_1794239344"
}
```

**Limits on `/chat`** (it spends Gemini calls): message ≤ 1,000 characters, species ≤ 100, ≤ 20 `rag_keys`,
≤ 20 history turns of ≤ 8,000 characters; 10 questions per client per minute (`CHAT_RATE_LIMIT`).

### 6.2 Internal endpoints (private, called only by api-service)

| Service | Endpoint | Request | Response |
|---|---|---|---|
| location-service | `POST /locate/photo`, `POST /locate`, `GET /jurisdictions`, `GET /species`, `GET /health` | as above | `LocationContext`; `/species` from the release's `classes.csv`; `/health`: `{status, release, jurisdictions, species}` |
| detector-service | `POST /detect`, `GET /health` | multipart `file` | as above (`boxes`: duplicates merged by NMS, at most `DETECTOR_MAX_BOXES`); `/health`: `{status, enabled, model}` |
| zero-shot-deploy | `POST /predict?state=&top_k=`, `GET /health` | multipart `file` | `{species, common_name, scientific_name, confidence, tier, confirmed, rag_keys, state, top_k, model}` |
| rag-service | `POST /chat`, `GET /health` | JSON `{question, species, rag_keys, location, history}` | `{answer, sources}`; `/health`: `{status, chromadb, chunks, index}` |

**The API's interactive docs (`/docs`)**

![API docs](../screenshots/api_docs.png)

---

## 7. Code organization

The repository separates **frontend**, **backend services** and **data science pipelines** into their own
folders under `src/`, each a self-contained unit with its own `Dockerfile`, dependency file and lockfile
(`pyproject.toml` + `uv.lock`, or `package.json` + `package-lock.json`), `README.md` and, for the app's
services, `tests/`.

```
Poisson/
├── .github/workflows/              # ci, deploy-app, retrain, promote-model, classes-refresh
├── docker-compose.yml              # every container (app + pipelines), local / VM
├── docker-compose.gcp.yml          # VM overrides (VM credentials, GPU)
├── docker-compose.ci.yml           # the app with stand-in models, for system tests
├── deploy.sh                       # Cloud Run deployment (alternative to GKE)
├── docs/                           # design.md (this document), testing.md, ml-pipeline.md, model-validation.md, blog/
├── pipeline/                       # end-to-end pipeline and smoke test (check.py)
├── screenshots/
└── src/
    │   # ---------- operations
    ├── deployment/                 # GKE: deployment container, Pulumi stacks, k8s/ YAML, scripts, model gate
    │   # ---------- frontend
    ├── frontend/                   # React + Vite web app
    │   └── src/  api.js · hooks/ (useConversation) · components/ · lib/ · styles/
    │   # ---------- backend (the running app)
    ├── api-service/                # FastAPI gateway: api/ (main, limits, monitoring, service_auth, user_auth, catch_log, feedback), tests/
    ├── location-service/           # jurisdiction + catch date server, tests/
    ├── detector-service/           # fish detector server (ONNX), tests/
    ├── zero-shot-deploy/           # fish identifier server (BioCLIP 2), tests/
    ├── llm-rag/                    # rag_service.py + chat.py (served), and the RAG pipeline (below), tests/
    ├── cnn-deploy/                 # CNN classifier server (alternative, not the default)
    │   # ---------- data science (offline pipelines, training, evaluation)
    ├── llm-rag/  (same folder)     # cli.py: download, chunk, species tags, embed, index; regs_data_input/
    ├── zero-shot/                  # classes, location tiers, jurisdictions, evaluation, releases
    ├── fish-detection/             # detector training, Vertex AI pipeline
    ├── image-preprocessing/        # image dataset pipeline (CNN)
    └── cnn-training/               # CNN training and notebook
```

| Category | Folders | Contents |
|---|---|---|
| **Frontend** | `src/frontend` | UI components, the conversation hook, the API client, styles, Vitest tests |
| **Backend** | `src/api-service`, `src/location-service`, `src/detector-service`, `src/zero-shot-deploy`, `src/llm-rag` (`rag_service.py`, `chat.py`, `rag_index.py`), `src/cnn-deploy` | Long-running HTTP services; unit and integration tests per service |
| **Data science** | `src/llm-rag` (`cli.py` and the pipeline modules), `src/zero-shot`, `src/fish-detection`, `src/image-preprocessing`, `src/cnn-training` | Data download and preprocessing, training, evaluation, publishing models and indexes; DVC pointer files |
| **Operations** | `src/deployment`, root compose files, `deploy.sh`, `cloudbuild.dockerfile.yaml`, `.github/`, `pipeline/` | Running, deploying, CI, end-to-end checks |

`src/llm-rag` holds both the RAG pipeline and its chat server because they share the configuration
(`rag_config.py`), the retrieval code (`chat.py`) and the index format; they ship as two images
(`Dockerfile` for the pipeline, `Dockerfile.rag-service` for the server).

**Conventions.** Settings come from environment variables with local defaults; each service's README has
its endpoints, settings and how to run and test it; tests are split into `tests/unit/`, `tests/integration/`
and `tests/system/`; Python code follows `ruff.toml`, JavaScript `eslint.config.js`.

---

## 8. Security and privacy

- **Exposure.** Only the frontend and api-service are public. On GKE the model and data services have only
  cluster-internal addresses; on Cloud Run they are private services that accept only the API's service account
  (Google ID tokens).
- **Sign-in.** With `GOOGLE_CLIENT_ID` set, anglers can sign in with Google from the top bar. It's optional by
  default: everything works signed out, and signing in keeps the catch log in their account (`/log`, which always
  needs it); `SIGN_IN_REQUIRED=true` puts a sign-in screen before everything instead. A Google ID token that's sent
  is verified (signature, audience, expiry, verified email, `ALLOWED_DOMAINS` / `ALLOWED_EMAILS`): `401` if
  invalid, `403` if the account isn't allowed. The token is the session, so no session store is needed; the page
  keeps it in `sessionStorage` and signs out when it expires.
- **Least privilege.** Each service runs as its own service account with only the roles it needs (read its
  bucket; rag-service also Vertex AI).
- **Secrets** never go in the repo: key files live in a `secrets/` folder next to it locally; GKE (Workload
  Identity) and Cloud Run use service accounts instead of keys. CI's tests need no credentials.
- **Abuse limits.** Size limits and a per-client rate limit on `/chat`, capped instances per service.
- **Privacy.** Nothing the angler sends is stored, except what they choose to keep: their catch log, in Firestore
  under their Google account ID, which only they can read and can delete in full from the app; and the photo and
  labels of a species correction they send (`/feedback`). Logs never contain the question's text, the photo, the
  caller's IP or the angler's email (only its domain); coordinates are never logged, are returned to the browser
  rounded to ~10 m, and are stored only as a logged catch's spot in the angler's own log (for their catch map).
  The privacy policy is at `/privacy.html`.

## 9. Known limitations

- Photos of a person holding a fish can mislead the classifier; the auto-crop helps, and the angler can adjust
  it. Species no regulation covers get "cannot confirm".
- The species corrections anglers send are stored but not yet used to score or retrain the models.
- Regulation documents cover 52 of the 61 listed states, territories and federal regions; elsewhere the chat answers from federal rules only and says so.
- Federal (Title 50) chunks have no species tags, and federal documents aren't filtered by region.
- On GKE, a new identifier version leaves identification unavailable for a few minutes while the new pod loads
  (the nodes have no room for two). On Cloud Run, the first photo after idling waits for the classifier to start.
- The app gives guidance, not legal advice; anglers should confirm with the official source it cites.
