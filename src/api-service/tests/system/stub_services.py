"""Stand-ins for the model services in the system test (docker-compose.ci.yml): one small server that answers
like detector-service (/detect), zero-shot-deploy (/predict) and rag-service (/chat).

The real ones need GCP credentials, a 1.7 GB model and a ChromaDB index, which CI doesn't have. These return
fixed answers in the same shapes, and echo back what they were sent (the jurisdiction, the species, the
history) so the system test can check the API forwarded it. Everything else in the flow is real: the
frontend, api-service and location-service.

    uvicorn tests.system.stub_services:app --port 8100
"""

from fastapi import FastAPI, File, HTTPException, UploadFile
from pydantic import BaseModel

app = FastAPI(title="Poisson stand-in model services (CI only)")

KNOWN_JURISDICTIONS = {"Florida", "Federal - Gulf", "Maine", "Texas"}  # enough for the system test


@app.get("/health")
def health():
    return {"status": "ok", "stub": True}


@app.post("/detect")
async def detect(file: UploadFile = File(...)):
    """detector-service: two fish, as boxes in a fixed 32x32 frame (the app scales them to the photo)."""
    if not await file.read():
        raise HTTPException(status_code=400, detail="The uploaded file is empty")
    return {
        "enabled": True,
        "found": True,
        "width": 32,
        "height": 32,
        "box": [4, 6, 18, 20],
        "confidence": 0.91,
        "boxes": [{"box": [4, 6, 18, 20], "confidence": 0.91}, {"box": [19, 14, 30, 28], "confidence": 0.62}],
    }


@app.post("/predict")
async def predict(file: UploadFile = File(...), state: str | None = None, top_k: int = 5):
    """zero-shot-deploy: always a dolphin (mahi-mahi), weighed by the jurisdiction it was sent."""
    if not await file.read():
        raise HTTPException(status_code=400, detail="The uploaded file is empty")
    if state and state not in KNOWN_JURISDICTIONS:
        raise HTTPException(status_code=400, detail=f"Unknown jurisdiction: {state}")
    guess = {
        "species": "dolphin",
        "common_name": "dolphin",
        "scientific_name": "Coryphaena hippurus",
        "confidence": 0.82,
        "tier": "home" if state else "elsewhere",
    }
    return {
        **guess,
        "confirmed": True,
        "rag_keys": ["dolphin"],
        "top_k": [guess],
        "model": "stub/ci",
    }


class Turn(BaseModel):
    role: str
    text: str


class ChatRequest(BaseModel):
    question: str | None = None
    species: str | None = None
    rag_keys: list[str] = []
    location: dict | None = None
    history: list[Turn] = []


@app.post("/chat")
def chat(request: ChatRequest):
    """rag-service: an answer that says what it was asked about, citing one source."""
    if request.question is None and not request.species:
        raise HTTPException(status_code=400, detail="Send a question or a species")
    place = (request.location or {}).get("jurisdiction", "an unknown place")
    topic = request.question or f"the rules for {request.species}"
    answer = (
        f"Stub answer about {topic} in {place} [1]. "
        f"(species: {request.species or 'none'}; keys: {','.join(request.rag_keys) or 'none'}; "
        f"history: {len(request.history)} turns)"
    )
    return {
        "answer": answer,
        "sources": [{"state": place, "title": "Stub regulations", "section": "Bag limits", "link": ""}],
    }
