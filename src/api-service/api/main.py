"""Poisson API service: the backend the frontend talks to.

Endpoints:
- GET  /health         liveness check
- POST /predict        identify the fish in a photo (forwards to zero-shot-deploy, BioCLIP 2, with the
                       confirmed location; or to cnn-deploy with CLASSIFIER=cnn)
- POST /detect         find the fish in a photo without classifying (the auto-crop preview,
                       forwarded to the detector-service; enabled is false when it's off or down)
- GET  /me             the signed-in angler (user_auth.py)
- GET, PUT, PATCH, DELETE /log...   the signed-in angler's catch log, kept in Firestore under their
                       account (catch_log.py), so it follows them to any device
- POST /feedback       the angler says the species was wrong (and what it was): the photo and the
                       correction are kept for a human-labelled test set (feedback.py)
- POST /chat           answer a fishing-regulations question with cited sources (forwarded to the
                       rag-service: llm-rag retrieval from ChromaDB + Gemini); size- and
                       rate-limited, since it spends Gemini calls (limits.py)
- POST /locate/photo   where and when the fish was caught, from the photo's GPS and date
- POST /locate         ... from the device's GPS, or the angler's own choice
- GET  /jurisdictions  the choices for picking a location by hand
- GET  /species        the species that may be around a jurisdiction (the explore map)
  (the /locate endpoints forward to the location-service)

Response shapes are the ones the frontend expects (see src/frontend/src/api.js).

On Cloud Run the services are private, so every forwarded request carries an ID token
(service_auth.py); in docker compose they're reached over plain http:// without one.

Every request is logged as one structured entry for Cloud Logging (monitoring.py).

With GOOGLE_CLIENT_ID set, the angler can sign in with Google (user_auth.py): a token that's sent must be
valid (401) and allowed (403). Signing in is optional unless SIGN_IN_REQUIRED=true; the catch log (/log)
always needs it.
"""

import os
import time
from typing import Annotated, Any, Literal

import httpx
from fastapi import Body, Depends, FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from pydantic import BaseModel, Field, ValidationError, field_validator, model_validator

from api import catch_log, feedback, limits, monitoring, user_auth
from api.service_auth import auth_headers

monitoring.configure()

# Browser origins allowed to call the API (the frontend's address), comma-separated
ALLOWED_ORIGINS = os.environ.get("ALLOWED_ORIGINS", "http://localhost:8080,http://127.0.0.1:8080").split(",")

# Which fish identifier /predict uses: "zero-shot" (src/zero-shot-deploy: BioCLIP 2, ~1,970 species,
# weighed by the location) or "cnn" (src/cnn-deploy: the trained CNN, 26 classes), set in the root
# docker-compose.yml
CLASSIFIER = os.environ.get("CLASSIFIER", "zero-shot")
ZERO_SHOT_DEPLOY_URL = os.environ.get("ZERO_SHOT_DEPLOY_URL", "http://zero-shot-deploy:8002")
CNN_DEPLOY_URL = os.environ.get("CNN_DEPLOY_URL", "http://cnn-deploy:8001")
# A photo takes a few seconds, but on Cloud Run the first one after idling waits for a new
# zero-shot-deploy instance to download and load BioCLIP 2 (1.7 GB), which can take over a minute.
# Cloud Run's request timeouts for api-service and zero-shot-deploy must be longer (deploy.sh)
PREDICT_TIMEOUT = float(os.environ.get("PREDICT_TIMEOUT", "180"))

# The fish detector behind /detect (src/detector-service), set in the root docker-compose.yml
DETECTOR_URL = os.environ.get("DETECTOR_URL", "http://detector-service:8004")

# The location-service (src/location-service), set in the root docker-compose.yml
LOCATION_SERVICE_URL = os.environ.get("LOCATION_SERVICE_URL", "http://location-service:8003")

# The regulation chat behind /chat (src/llm-rag/rag_service.py), set in the root docker-compose.yml
RAG_SERVICE_URL = os.environ.get("RAG_SERVICE_URL", "http://rag-service:8005")
# Retrieval plus a Gemini answer usually takes a few seconds; allow for a slow model call
RAG_TIMEOUT = float(os.environ.get("RAG_TIMEOUT", "90"))

app = FastAPI(title="Poisson API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
    expose_headers=["X-Request-ID"],  # monitoring.py's ID for the request, readable by the app
)
# Compress large responses (a state's species list is ~160 KB of JSON, ~20 KB compressed)
app.add_middleware(GZipMiddleware, minimum_size=2048)
# Added last, so it's the outermost: it logs every response, CORS errors included
app.middleware("http")(monitoring.log_requests)


# Request and response shapes
class Guess(BaseModel):
    species: str
    common_name: str | None = None
    scientific_name: str | None = None
    confidence: float
    tier: str | None = None


class Prediction(BaseModel):
    """species and confidence come from either classifier; the rest only from zero-shot-deploy
    (left out of the response for the CNN)."""

    species: str  # a class key, e.g. "dolphin" (zero-shot) or "mahi_mahi" (CNN)
    confidence: float
    common_name: str | None = None  # "dolphin" is mahi-mahi's regulation name; see scientific_name
    scientific_name: str | None = None
    # False below the confidence cutoff (0.7) or for non_fish: don't name the species, show top_k
    confirmed: bool | None = None
    rag_keys: list[str] | None = None  # what llm-rag searches for ("scup", "porgies"); [] if no rules
    tier: str | None = None  # home / nearby / elsewhere in the given jurisdiction
    top_k: list[Guess] | None = None
    model: str | None = None


class Box(BaseModel):
    box: list[int]  # [x1, y1, x2, y2], margin-expanded, in image pixels
    confidence: float


class Detection(BaseModel):
    enabled: bool  # detector-service running with DETECTOR_ENABLED (not false)
    found: bool
    width: int  # original image size the box coordinates refer to
    height: int
    box: list[int] | None = None  # the most confident fish: [x1, y1, x2, y2], margin-expanded, in image pixels
    confidence: float | None = None
    boxes: list[Box] = []  # every fish found, most confident first (box / confidence are boxes[0])


class LogPlace(BaseModel):
    jurisdiction: str = Field(max_length=100)
    kind: Literal["state", "federal", "none"]
    nearest_state: str | None = Field(None, max_length=100)
    label: str | None = Field(None, max_length=200)
    catch_date: str | None = Field(None, max_length=10)


# Where a catch's spot came from: the photo's GPS, the phone's location, or a pin placed on the map
SpotSource = Literal["photo", "phone", "pin"]
SPOT_DECIMALS = 4  # ~10 m: a fishing spot, no finer (location-service rounds the same way)


def _spot_precision(value):
    return None if value is None else round(value, SPOT_DECIMALS)


# A thumbnail, as the frontend makes it: a JPEG (or PNG) data URL of at most ~250 KB
PHOTO_PATTERN = r"^data:image/(jpeg|png|webp);base64,[A-Za-z0-9+/=]+$"
ENTRY_ID = r"^[A-Za-z0-9_-]{1,64}$"
DATE = r"^\d{4}-\d{2}-\d{2}$"


class LogEntry(BaseModel):
    """One catch in an angler's log: the fields of the frontend's entry (hooks/useCatchLog.js)."""

    id: str = Field(pattern=ENTRY_ID)
    savedAt: str = Field(max_length=40)  # ISO time the catch was logged; the log is newest first
    species: str = Field(min_length=1, max_length=limits.MAX_SPECIES_CHARS)
    scientificName: str | None = Field(None, max_length=limits.MAX_SPECIES_CHARS)
    confidence: float | None = Field(None, ge=0, le=1)
    corrected: bool = False  # named by the angler, not the classifier
    ragKeys: list[Annotated[str, Field(max_length=limits.MAX_KEY_CHARS)]] = Field([], max_length=limits.MAX_RAG_KEYS)
    date: str = Field(pattern=DATE)
    jurisdiction: str | None = Field(None, max_length=100)
    placeLabel: str | None = Field(None, max_length=200)
    place: LogPlace | None = None
    photo: str | None = Field(None, max_length=limits.MAX_LOG_PHOTO_CHARS, pattern=PHOTO_PATTERN)
    note: str = Field("", max_length=limits.MAX_NOTE_CHARS)
    # The catch's spot, for the angler's catch map: both or neither, kept to ~10 m. spotSource: from the
    # photo's GPS, the phone's location, or a pin the angler placed
    latitude: float | None = Field(None, ge=-90, le=90)
    longitude: float | None = Field(None, ge=-180, le=180)
    spotSource: SpotSource | None = None

    _round_coordinates = field_validator("latitude", "longitude")(_spot_precision)

    @model_validator(mode="after")
    def _whole_spot(self):
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("A spot needs both latitude and longitude")
        if self.latitude is None:
            self.spotSource = None
        return self


class LogChanges(BaseModel):
    """Fields to change on an entry (PATCH): only those sent."""

    species: str | None = Field(None, min_length=1, max_length=limits.MAX_SPECIES_CHARS)
    scientificName: str | None = Field(None, max_length=limits.MAX_SPECIES_CHARS)
    confidence: float | None = Field(None, ge=0, le=1)
    corrected: bool | None = None
    ragKeys: list[Annotated[str, Field(max_length=limits.MAX_KEY_CHARS)]] | None = Field(
        None, max_length=limits.MAX_RAG_KEYS
    )
    date: str | None = Field(None, pattern=DATE)
    jurisdiction: str | None = Field(None, max_length=100)
    placeLabel: str | None = Field(None, max_length=200)
    place: LogPlace | None = None
    photo: str | None = Field(None, max_length=limits.MAX_LOG_PHOTO_CHARS, pattern=PHOTO_PATTERN)
    note: str | None = Field(None, max_length=limits.MAX_NOTE_CHARS)
    # null removes the spot (send both); checked as a whole once applied to the entry
    latitude: float | None = Field(None, ge=-90, le=90)
    longitude: float | None = Field(None, ge=-180, le=180)
    spotSource: SpotSource | None = None


class LogImport(BaseModel):
    entries: list[LogEntry] = Field(max_length=catch_log.MAX_ENTRIES)


class FeedbackReceipt(BaseModel):
    stored: bool  # the photo and correction were saved (feedback.py); False: logged only
    id: str


class ChatTurn(BaseModel):
    role: Literal["user", "bot"]
    text: str = Field(max_length=limits.MAX_TURN_CHARS)


class Location(BaseModel):
    """Where and when the fish was caught: the fields of location-service's LocationContext the
    regulations depend on: rag-service searches that state's (or the federal) rules and tells the
    LLM the catch date, for seasons."""

    jurisdiction: str = Field(max_length=100)  # a state, "Federal - <region>", or "none"
    kind: Literal["state", "federal", "none"]
    nearest_state: str | None = Field(None, max_length=100)  # federal waters: the state the angler lands in
    catch_date: str | None = Field(None, max_length=10)  # YYYY-MM-DD


class ChatRequest(BaseModel):
    """The size limits (api/limits.py) refuse anything bigger than a real chat, with a 422."""

    # None: first answer after a photo (no question typed)
    message: str | None = Field(None, max_length=limits.MAX_QUESTION_CHARS)
    # species identified from the photo, if any (its display name)
    species: str | None = Field(None, max_length=limits.MAX_SPECIES_CHARS)
    history: list[ChatTurn] = Field([], max_length=limits.MAX_HISTORY_TURNS)
    location: Location | None = None  # confirmed location of the catch, if any
    # the species' keys for llm-rag (from /predict), if any
    rag_keys: list[Annotated[str, Field(max_length=limits.MAX_KEY_CHARS)]] = Field([], max_length=limits.MAX_RAG_KEYS)


class Source(BaseModel):
    state: str
    title: str
    section: str = ""
    link: str = ""


class ChatResponse(BaseModel):
    answer: str  # cites sources as [1], [2], ... in the order of `sources`
    sources: list[Source] = []


@app.get("/health")
def health():
    return {"status": "ok"}


# Every endpoint below this needs a signed-in angler when sign-in is on (user_auth.py)
SIGNED_IN = [Depends(user_auth.require_user)]


@app.get("/me", dependencies=SIGNED_IN)
def me(request: Request):
    """The signed-in angler ({email, name, picture}), or {"signed_in": false} when sign-in is off."""
    user = getattr(request.state, "user", None)
    return {"signed_in": user is not None, **(user or {})}


async def _forward_photo(service, url, file, params=None, timeout=PREDICT_TIMEOUT):
    """Validate an uploaded photo and forward it to a model service, returning its JSON response."""
    if not (file.content_type or "").startswith("image/"):
        raise HTTPException(status_code=400, detail="Upload an image file")
    image = await file.read()
    if not image:
        raise HTTPException(status_code=400, detail="The uploaded file is empty")
    monitoring.note(image_kb=round(len(image) / 1024))

    started = time.perf_counter()
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.post(
                url, params=params, headers=auth_headers(url), files={"file": (file.filename, image, file.content_type)}
            )
    except httpx.HTTPError:
        monitoring.call(service, None, started)
        raise HTTPException(status_code=503, detail="The fish identifier is not available right now") from None
    monitoring.call(service, response.status_code, started)
    if response.status_code == 400:
        # The image couldn't be decoded, or zero-shot-deploy doesn't know the jurisdiction
        raise HTTPException(status_code=400, detail=response.json().get("detail", "Could not read the image"))
    if response.status_code != 200:
        raise HTTPException(status_code=502, detail="The fish identifier returned an error")
    return response.json()


@app.post("/predict", response_model=Prediction, response_model_exclude_none=True, dependencies=SIGNED_IN)
async def predict(file: UploadFile = File(...), jurisdiction: str | None = Form(None), crop: bool = True):
    """jurisdiction: the confirmed location (a state or "Federal - <region>"; leave it out, or send
    "none", when unknown or outside US waters). zero-shot-deploy favours the species found there.
    crop=false: classify the photo exactly as sent (the frontend sends it after /detect, when it has
    already cropped the photo itself, or the angler asked for the full one)."""
    if CLASSIFIER == "cnn":
        # The CNN doesn't use the location; crop only matters to it (cnn-deploy holds the detector)
        service, url, params = "cnn-deploy", f"{CNN_DEPLOY_URL}/predict", {"crop": "true" if crop else "false"}
    else:
        service, url = "zero-shot-deploy", f"{ZERO_SHOT_DEPLOY_URL}/predict"
        params = {"state": jurisdiction} if jurisdiction and jurisdiction != "none" else {}
    monitoring.note(jurisdiction=jurisdiction)
    result = await _forward_photo(service, url, file, params=params)
    # What the model answered, to follow its confidence and how often it can't confirm a species,
    # and which model answered (zero-shot-deploy's release and BioCLIP 2 version), to compare releases
    monitoring.note(
        species=result.get("species"),
        confidence=result.get("confidence"),
        confirmed=result.get("confirmed"),
        tier=result.get("tier"),
        model=result.get("model") or CLASSIFIER,
    )

    # The response model keeps the fields above (the CNN's top_k entries have no names; dropped)
    if CLASSIFIER == "cnn":
        return {"species": result["species"], "confidence": result["confidence"]}
    return result


@app.post("/detect", response_model=Detection, dependencies=SIGNED_IN)
async def detect(file: UploadFile = File(...)):
    """The auto-crop preview: where the detector would crop, without classifying. When the
    detector-service is disabled (DETECTOR_ENABLED=false) or not reachable, the feature is
    reported as disabled instead of failing the photo flow."""
    try:
        result = await _forward_photo("detector-service", f"{DETECTOR_URL}/detect", file, timeout=30.0)
        monitoring.note(
            found=result.get("found"), confidence=result.get("confidence"), fish=len(result.get("boxes") or [])
        )
        return result
    except HTTPException as error:
        if error.status_code == 503:
            return {"enabled": False, "found": False, "width": 0, "height": 0}
        raise


# The catch log: the signed-in angler's own catches (catch_log.py). Plain (not async) handlers: the
# Firestore client blocks, so FastAPI runs them in its thread pool
def log_owner(request: Request, user=Depends(user_auth.require_user)):
    """Dependency: the account the log belongs to, always the verified token's, never anything in the
    request. Checked before the body is read, so a signed-out request is told to sign in."""
    if user is None:
        # Signed out with sign-in on: sign in first (401); sign-in off: there are no accounts (400)
        status = 401 if user_auth.enabled() else 400
        raise HTTPException(status_code=status, detail="Sign in to keep your log in your account")
    monitoring.note(log_action=request.method)
    return user["id"]


def _log_store():
    try:
        return catch_log.store()
    except Exception as error:  # no credentials, Firestore not reachable
        raise HTTPException(status_code=503, detail="Your log isn't available right now") from error


def _log_call(fn, *args):
    try:
        return fn(*args)
    except HTTPException:
        raise
    except catch_log.LogFull:
        raise HTTPException(status_code=409, detail=f"Your log is full ({catch_log.MAX_ENTRIES} catches)") from None
    except Exception as error:
        monitoring.note(log_error=type(error).__name__)
        raise HTTPException(status_code=503, detail="Your log isn't available right now") from error


@app.get("/log")
def get_log(owner: str = Depends(log_owner)):
    """Your catches, newest first."""
    entries = _log_call(_log_store().list, owner)
    monitoring.note(log_entries=len(entries))
    return {"entries": entries}


@app.put("/log/{entry_id}")
def put_log_entry(entry_id: str, entry: LogEntry, owner: str = Depends(log_owner)):
    """Add a catch, or replace it (the frontend makes the id, so a retried save doesn't add it twice)."""
    if entry.id != entry_id:
        raise HTTPException(status_code=400, detail="The entry's id doesn't match the address")
    _log_call(_log_store().put, owner, entry.model_dump())
    return entry.model_dump()


@app.patch("/log/{entry_id}")
def patch_log_entry(entry_id: str, changes: LogChanges, owner: str = Depends(log_owner)):
    """Change some of a catch's fields (a note, the species, the place...)."""
    store = _log_store()
    entry = _log_call(store.get, owner, entry_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="No such catch in your log")
    entry.update(changes.model_dump(exclude_unset=True))
    try:
        entry = LogEntry(**entry).model_dump()  # still a whole, valid entry (e.g. no species: null)
    except ValidationError as error:
        raise HTTPException(status_code=422, detail="That change would leave the catch incomplete") from error
    _log_call(store.put, owner, entry)
    return entry


@app.delete("/log/{entry_id}")
def delete_log_entry(entry_id: str, owner: str = Depends(log_owner)):
    if not _log_call(_log_store().delete, owner, entry_id):
        raise HTTPException(status_code=404, detail="No such catch in your log")
    return {"deleted": 1}


@app.delete("/log")
def delete_log(owner: str = Depends(log_owner)):
    """Delete your whole log."""
    return {"deleted": _log_call(_log_store().delete_all, owner)}


@app.post("/log/import")
def import_log(body: LogImport, owner: str = Depends(log_owner)):
    """Bring the catches kept in this browser into your account. Entries already there are left as
    they are, so importing twice adds nothing."""
    added = _log_call(_log_store().put_many, owner, [e.model_dump() for e in body.entries])
    monitoring.note(log_imported=added)
    return {"imported": added}


@app.post("/feedback", response_model=FeedbackReceipt, dependencies=SIGNED_IN)
async def give_feedback(
    http_request: Request,
    file: UploadFile = File(...),
    predicted: str | None = Form(None, max_length=limits.MAX_SPECIES_CHARS),
    correct: str = Form(..., min_length=1, max_length=limits.MAX_SPECIES_CHARS),
    confidence: float | None = Form(None, ge=0, le=1),
    jurisdiction: str | None = Form(None, max_length=100),
    model: str | None = Form(None, max_length=100),
    note: str | None = Form(None, max_length=limits.MAX_NOTE_CHARS),
):
    """The angler's correction: "it's not a scup, it's a pinfish". The photo (the crop they confirmed,
    as classified) and the fields are stored under FEEDBACK_DIR and, if set, FEEDBACK_BUCKET, as
    labelled examples the models can be scored against. Rate-limited like the chat."""
    if not (file.content_type or "").startswith("image/"):
        raise HTTPException(status_code=400, detail="Upload an image file")
    image = await file.read()
    if not image:
        raise HTTPException(status_code=400, detail="The uploaded file is empty")
    if len(image) > limits.MAX_FEEDBACK_IMAGE_BYTES:
        raise HTTPException(status_code=422, detail="The photo is too large")
    limits.check_chat_rate(http_request)
    record = {
        "predicted": predicted,
        "correct": correct.strip(),
        "confidence": confidence,
        "jurisdiction": jurisdiction,
        "model": model,
        "note": note.strip() if note else None,
        "content_type": file.content_type,
    }
    # The correction goes in the log as well, so it's counted even when nothing can be stored
    monitoring.note(
        feedback=True, predicted=predicted, correct=record["correct"], jurisdiction=jurisdiction, model=model
    )
    feedback_id, stored = await feedback.store(image, record)
    return {"stored": stored, "id": feedback_id}


@app.post("/chat", response_model=ChatResponse, dependencies=SIGNED_IN)
async def chat(request: ChatRequest, http_request: Request):
    """Forward the question, the identified species (and its rag_keys), the location and the
    conversation to rag-service, which answers from the regulation documents with cited sources.
    Each client may ask limits.CHAT_RATE_LIMIT questions a minute (429 beyond that)."""
    if request.message is None and not request.species:
        raise HTTPException(status_code=400, detail="Send a message or a species")
    # The question's length, never its text
    monitoring.note(
        question_chars=len(request.message) if request.message else 0,
        species=request.species,
        jurisdiction=request.location.jurisdiction if request.location else None,
        history_turns=len(request.history),
    )
    limits.check_chat_rate(http_request)
    payload = {
        "question": request.message,
        "species": request.species,
        "rag_keys": request.rag_keys,
        "location": request.location.model_dump() if request.location else None,
        "history": [turn.model_dump() for turn in request.history],
    }
    started = time.perf_counter()
    try:
        async with httpx.AsyncClient(timeout=RAG_TIMEOUT) as client:
            response = await client.post(f"{RAG_SERVICE_URL}/chat", json=payload, headers=auth_headers(RAG_SERVICE_URL))
    except httpx.HTTPError:
        monitoring.call("rag-service", None, started)
        raise HTTPException(status_code=503, detail="The regulations assistant is not available right now") from None
    monitoring.call("rag-service", response.status_code, started)
    if response.status_code in (400, 422):
        raise HTTPException(status_code=400, detail=response.json().get("detail", "Bad request"))
    if response.status_code == 503:
        raise HTTPException(status_code=503, detail="The regulation documents are not available right now")
    if response.status_code != 200:
        raise HTTPException(status_code=502, detail="The regulations assistant returned an error")
    result = response.json()
    monitoring.note(sources=len(result.get("sources", [])))  # 0: answered without citing anything
    return result


# Location: forwarded to location-service, whose answers (LocationContext) pass through unchanged
async def location_service(method: str, path: str, **kwargs) -> Any:
    started = time.perf_counter()
    try:
        headers = auth_headers(LOCATION_SERVICE_URL)
        async with httpx.AsyncClient(timeout=15.0) as client:
            if method == "GET":
                response = await client.get(f"{LOCATION_SERVICE_URL}{path}", headers=headers, **kwargs)
            else:
                response = await client.post(f"{LOCATION_SERVICE_URL}{path}", headers=headers, **kwargs)
    except httpx.HTTPError:
        monitoring.call("location-service", None, started)
        raise HTTPException(status_code=503, detail="The location service is not available right now") from None
    monitoring.call("location-service", response.status_code, started)
    if response.status_code in (400, 422):
        # A bad request (unknown jurisdiction, impossible coordinates, unreadable photo): pass it on
        raise HTTPException(status_code=response.status_code, detail=response.json().get("detail", "Bad request"))
    if response.status_code != 200:
        raise HTTPException(status_code=502, detail="The location service returned an error")
    return response.json()


@app.post("/locate/photo", dependencies=SIGNED_IN)
async def locate_photo(file: UploadFile = File(...), client_date: str | None = Form(None)):
    """The photo's GPS and date. No GPS: found is false (ask for the device's GPS or a choice)."""
    if not (file.content_type or "").startswith("image/"):
        raise HTTPException(status_code=400, detail="Upload an image file")
    image = await file.read()
    if not image:
        raise HTTPException(status_code=400, detail="The uploaded file is empty")
    data = {"client_date": client_date} if client_date else {}
    return await location_service(
        "POST", "/locate/photo", files={"file": (file.filename, image, file.content_type)}, data=data
    )


@app.post("/locate", dependencies=SIGNED_IN)
async def locate(request: dict[str, Any] = Body(...)):
    """The device's GPS ({latitude, longitude, accuracy_m}) or a choice ({jurisdiction}); see
    location-service's README for the fields."""
    return await location_service("POST", "/locate", json=request)


@app.get("/jurisdictions", dependencies=SIGNED_IN)
async def jurisdictions():
    return await location_service("GET", "/jurisdictions")


@app.get("/species", dependencies=SIGNED_IN)
async def species(jurisdiction: str = Query(..., max_length=100)):
    """The species that may be around a jurisdiction (a state, "Federal - <region>" or "none"): the
    classifier's classes that are home there and nearby, regulated ones first. From location-service,
    which reads them from the same zero-shot release as the boundaries."""
    monitoring.note(jurisdiction=jurisdiction)
    return await location_service("GET", "/species", params={"jurisdiction": jurisdiction})
