"""Poisson API service: the backend the frontend talks to.

Endpoints:
- GET  /health   liveness check
- POST /predict  identify the fish in a photo (future: CNN from cnn-training)
- POST /chat     answer a fishing-regulations question (future: llm-rag retrieval + Gemini)

/predict and /chat return placeholder answers for now, in the shapes the
frontend expects (see src/frontend/api.js), so the two can be connected
before the models are wired in.
"""
import os
from typing import Literal

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

# Browser origins allowed to call the API (the frontend's address), comma-separated
ALLOWED_ORIGINS = os.environ.get(
    "ALLOWED_ORIGINS", "http://localhost:8080,http://127.0.0.1:8080"
).split(",")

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


@app.post("/predict", response_model=Prediction)
async def predict(file: UploadFile = File(...)):
    if not (file.content_type or "").startswith("image/"):
        raise HTTPException(status_code=400, detail="Upload an image file")
    image = await file.read()
    if not image:
        raise HTTPException(status_code=400, detail="The uploaded file is empty")

    # Placeholder until the CNN is connected
    return Prediction(species="Largemouth bass", confidence=0.92)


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
