"""Regulation chat server: api-service's /chat forwards here.

Endpoints:
- GET  /health   liveness, and whether ChromaDB's collection is reachable (and how many chunks it holds)
- POST /chat     answer a regulations question with cited sources (chat.answer())

Run (inside the llm-rag image; the root docker-compose.yml starts it as rag-service on port 8005):
    uvicorn rag_service:app --host 0.0.0.0 --port 8005

Needs GCP_PROJECT and credentials for Vertex AI (Gemini embeddings and answers), and the index:
- ChromaDB server (default; docker compose): loaded by `python cli.py --pipeline`
  (CHROMADB_HOST / CHROMADB_PORT, default chromadb:8000)
- Embedded (Cloud Run, Kubernetes; CHROMADB_PATH set): at startup it downloads RAG_INDEX ("latest"
  or index_<timestamp>) from gs://$GCS_BUCKET_NAME/chromadb/, published by `python cli.py
  --publish-index`, into CHROMADB_PATH and opens it in-process. It refuses to start if the index was
  built with another chromadb version or other embedding settings (see rag_index.py).

Species lists: once, at startup, species.csv and species_names.csv are copied into species/ if they're
not already there (`dvc pull species` or --resolve-species puts them there): from the embedded index,
which carries the lists its species tags were made with, or else (the ChromaDB server, or an index
published before indexes carried them) from gs://$GCS_BUCKET_NAME/species/ (written by
`cli.py --upload-species`). Questions read them from memory
(species_tags.read_species_csv), never from the bucket. Without them, questions still work, but
chunks tagged with the species can't be preferred.
"""

import logging
import os
import shutil
from contextlib import asynccontextmanager
from typing import Annotated, Literal

import chat
import rag_index
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field
from rag_config import (
    CHROMADB_PATH,
    MAX_HISTORY_TURNS,
    MAX_KEY_CHARS,
    MAX_QUESTION_CHARS,
    MAX_RAG_KEYS,
    MAX_SPECIES_CHARS,
    MAX_TURN_CHARS,
    RAG_INDEX,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("rag-service")

GCS_BUCKET_NAME = os.environ.get("GCS_BUCKET_NAME")
SPECIES_FILES = [chat.SPECIES_CSV, chat.SPECIES_NAMES_CSV]


def download_species_files(index_folder=None):
    """Copy the species lists that are missing locally from the embedded index in index_folder, or
    else from gs://<bucket>/species/ (startup only)."""
    missing = [path for path in SPECIES_FILES if not os.path.exists(path)]
    if not missing:
        log.info("Using the species lists in %s/", chat.SPECIES_FOLDER)
        return
    bundled = rag_index.bundled_species(index_folder)
    if all(os.path.basename(path) in bundled for path in missing):
        os.makedirs(chat.SPECIES_FOLDER, exist_ok=True)
        for path in missing:
            shutil.copy2(bundled[os.path.basename(path)], path)
        log.info("Using the species lists packed with the index in %s", index_folder)
        return
    if not GCS_BUCKET_NAME:
        log.warning(
            "No species lists in %s/ and GCS_BUCKET_NAME is not set; species tags won't be used", chat.SPECIES_FOLDER
        )
        return
    try:
        from google.cloud import storage

        bucket = storage.Client(project=chat.GCP_PROJECT).bucket(GCS_BUCKET_NAME)
        os.makedirs(chat.SPECIES_FOLDER, exist_ok=True)
        for path in missing:
            bucket.blob(f"species/{os.path.basename(path)}").download_to_filename(path)
            log.info("Downloaded gs://%s/species/%s", GCS_BUCKET_NAME, os.path.basename(path))
    except Exception as error:  # a missing list only turns off species tags; keep serving
        log.warning("Could not download the species lists (%s); species tags won't be used", error)


def prepare_index():
    """Embedded mode: download the published index into CHROMADB_PATH (startup only).

    Errors stop the server from starting, so a deploy with a missing or mismatched index fails
    at once instead of answering every question with an error."""
    if not CHROMADB_PATH:
        log.info("Using the ChromaDB server at %s:%s", chat.CHROMADB_HOST, chat.CHROMADB_PORT)
        return None
    if not GCS_BUCKET_NAME:
        metadata = rag_index.local_metadata(CHROMADB_PATH)
        if metadata is None:
            raise RuntimeError(f"CHROMADB_PATH={CHROMADB_PATH} has no index and GCS_BUCKET_NAME is not set")
        rag_index.check(metadata)
    else:
        from google.cloud import storage

        bucket = storage.Client(project=chat.GCP_PROJECT).bucket(GCS_BUCKET_NAME)
        metadata = rag_index.fetch(bucket, RAG_INDEX, CHROMADB_PATH)
    log.info(
        "Using embedded index %s in %s: %s chunks, built %s from docs %s",
        metadata["name"],
        CHROMADB_PATH,
        metadata["chunks"],
        metadata["created"],
        metadata.get("docs_version") or "?",
    )
    return metadata


def collection():
    """The ChromaDB collection, looked up per request (a quick local call): `cli.py --load` deletes
    and recreates it, which would break a handle kept from startup, and ChromaDB can start later."""
    return chat.get_collection()


@asynccontextmanager
async def lifespan(app):
    # The index first: an embedded index brings the species lists its tags were made with
    app.state.index = prepare_index()
    download_species_files(CHROMADB_PATH if app.state.index else None)
    yield


app = FastAPI(title="Poisson regulation chat", lifespan=lifespan)


class ChatTurn(BaseModel):
    role: Literal["user", "bot"]
    text: str = Field(max_length=MAX_TURN_CHARS)


class Location(BaseModel):
    jurisdiction: str = Field(max_length=100)  # a state, "Federal - <region>", or "none"
    kind: Literal["state", "federal", "none"]
    nearest_state: str | None = Field(None, max_length=100)  # federal waters: the state the angler lands in
    catch_date: str | None = Field(None, max_length=10)  # YYYY-MM-DD


class ChatRequest(BaseModel):
    """Requests bigger than a real chat are refused (422) before any Gemini call (rag_config.py)."""

    # None: the first answer after a photo (then species or rag_keys is needed)
    question: str | None = Field(None, max_length=MAX_QUESTION_CHARS)
    species: str | None = Field(None, max_length=MAX_SPECIES_CHARS)  # the identified fish's display name
    # its class keys from the classifier: the species tags to prefer
    rag_keys: list[Annotated[str, Field(max_length=MAX_KEY_CHARS)]] = Field([], max_length=MAX_RAG_KEYS)
    location: Location | None = None
    history: list[ChatTurn] = Field([], max_length=MAX_HISTORY_TURNS)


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
    try:
        chunks = collection().count()
    except Exception as error:
        log.warning("ChromaDB not reachable: %s", error)
        return {"status": "ok", "chromadb": False, "chunks": None}
    index = getattr(app.state, "index", None)
    return {"status": "ok", "chromadb": True, "chunks": chunks, **({"index": index["name"]} if index else {})}


@app.post("/chat", response_model=ChatResponse)
def chat_endpoint(request: ChatRequest):
    if request.question is None and not (request.species or request.rag_keys):
        raise HTTPException(status_code=400, detail="Send a question or a species")
    try:
        db = collection()
    except Exception as error:
        log.error("ChromaDB not reachable: %s", error)
        raise HTTPException(status_code=503, detail="The regulation documents are not available right now") from error

    try:
        result = chat.answer(
            question=request.question,
            species=request.species,
            rag_keys=request.rag_keys,
            location=request.location.model_dump() if request.location else None,
            history=[turn.model_dump() for turn in request.history],
            collection=db,
        )
    except Exception:
        log.exception("Answering failed")
        raise HTTPException(status_code=502, detail="Could not answer from the regulation documents") from None

    log.info(
        "chat: states=%s species=%s retrieved=%d cited=%d",
        result["states"],
        list(result["species"]),
        len(result["retrieved"]),
        len(result["sources"]),
    )
    sources = [
        Source(
            state=s.get("state", ""),
            title=s.get("title") or s.get("doc", ""),
            section=s.get("section", ""),
            link=s.get("link", ""),
        )
        for s in result["sources"]
    ]
    return ChatResponse(answer=result["answer"], sources=sources)
