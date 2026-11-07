"""Poisson API service: the backend the frontend talks to.

Endpoints:
- GET  /health   liveness check
- POST /predict  identify the fish in a photo (forwards to the cnn-deploy service)
- POST /detect   find the fish in a photo without classifying (the auto-crop preview)
- POST /chat     answer a fishing-regulations question (future: llm-rag retrieval + Gemini)

/chat still returns placeholder answers, in the shape the frontend expects
(see src/frontend/api.js), until llm-rag is wired in.
"""
import os
from typing import Literal

import httpx
from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

# Browser origins allowed to call the API (the frontend's address), comma-separated
ALLOWED_ORIGINS = os.environ.get(
    "ALLOWED_ORIGINS", "http://localhost:8080,http://127.0.0.1:8080"
).split(",")

# The cnn-deploy service (src/cnn-deploy), set in the root docker-compose.yml
CNN_DEPLOY_URL = os.environ.get("CNN_DEPLOY_URL", "http://cnn-deploy:8001")

app = FastAPI(title="Poisson API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)


# Request and response shapes
class Prediction(BaseModel):
    species: str
    confidence: float


class Detection(BaseModel):
    enabled: bool                   # detector configured on cnn-deploy (DETECTOR_MODEL)
    found: bool
    width: int                      # original image size the box coordinates refer to
    height: int
    box: list[int] | None = None    # [x1, y1, x2, y2], margin-expanded, in image pixels
    confidence: float | None = None


class ChatTurn(BaseModel):
    role: Literal["user", "bot"]
    text: str


class ChatRequest(BaseModel):
    message: str | None = None   # None: first answer after a photo (no question typed)
    species: str | None = None   # species identified from the photo, if any
    history: list[ChatTurn] = []


class Source(BaseModel):
    state: str
    title: str
    section: str = ""
    link: str = ""


class ChatResponse(BaseModel):
    answer: str                  # cites sources as [1], [2], ... in the order of `sources`
    sources: list[Source] = []


@app.get("/health")
def health():
    return {"status": "ok"}


async def _forward_photo(path, file, params=None):
    """Forward an uploaded photo to cnn-deploy and return its JSON response."""
    if not (file.content_type or "").startswith("image/"):
        raise HTTPException(status_code=400, detail="Upload an image file")
    image = await file.read()
    if not image:
        raise HTTPException(status_code=400, detail="The uploaded file is empty")

    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            response = await client.post(
                f"{CNN_DEPLOY_URL}{path}",
                params=params,
                files={"file": (file.filename, image, file.content_type)},
            )
    except httpx.HTTPError:
        raise HTTPException(status_code=503, detail="The fish identifier is not available right now")
    if response.status_code == 400:
        # cnn-deploy couldn't decode the image
        raise HTTPException(status_code=400, detail=response.json().get("detail", "Could not read the image"))
    if response.status_code != 200:
        raise HTTPException(status_code=502, detail="The fish identifier returned an error")
    return response.json()


@app.post("/predict", response_model=Prediction)
async def predict(file: UploadFile = File(...), crop: bool = True):
    # crop=false skips the auto-crop when the user asked for the full photo
    # cnn-deploy also returns top_k and model; response_model keeps species + confidence
    return await _forward_photo("/predict", file, params={"crop": "true" if crop else "false"})


@app.post("/detect", response_model=Detection)
async def detect(file: UploadFile = File(...)):
    # The auto-crop preview: where /predict would crop, without classifying
    return await _forward_photo("/detect", file)


@app.post("/chat", response_model=ChatResponse)
def chat(request: ChatRequest):
    # Placeholder until llm-rag is connected; never real regulations
    species = request.species
    if request.message is None:
        if not species:
            raise HTTPException(status_code=400, detail="Send a message or a species")
        answer = (f"Species identified: {species}\n\n"
                  f"Regulations (placeholder from the API): once Poisson is connected, the size limits, "
                  f"bag limits and seasons for {species.lower()} will appear here, with sources [1].\n\n"
                  f"Which state are you fishing in?")
    else:
        about = f" about {species.lower()}" if species else ""
        answer = (f"(Placeholder answer from the API{about}) You asked: \"{request.message}\". "
                  f"Once Poisson is connected, the answer will come from the fishing regulation "
                  f"documents, with sources [1].")

    return ChatResponse(answer=answer, sources=[PLACEHOLDER_SOURCE])


PLACEHOLDER_SOURCE = Source(
    state="Example",
    title="Placeholder regulation document",
    section="Size and bag limits",
    link="https://www.ecfr.gov/current/title-50",
)
