"""Last pipeline step: send the sample photo through the app the way the web app does, check each
answer and save it.

  input:  sample_input/black_crappie.jpg, an angler holding a black crappie caught in Georgia
  steps:  /locate -> /detect -> /predict -> /chat (first answer) -> /chat (follow-up question)
  output: output/<step>.json, and logs/04_check.log

Fails (exit 1) when a step errors, a response is missing what the app needs, the photo is
confidently identified as the wrong species, or an answer cites no sources. API_URL picks the API:
the local one (default, in docker compose) or the deployed one on Cloud Run.

Standard library only, so it runs in a plain python image.
"""

import datetime
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

API = os.environ.get("API_URL", "http://api-service:9000").rstrip("/")
HERE = Path(__file__).parent
PHOTO = HERE / "sample_input" / "black_crappie.jpg"
OUT = HERE / "output"
LOG = HERE / "logs" / "04_check.log"

JURISDICTION = {"jurisdiction": "Georgia"}
KIND = "state"
EXPECTED = "Pomoxis nigromaculatus"  # black crappie
QUESTION = "What is the daily limit for {species} in Georgia?"
# The first photo after idling waits for the identifier to load (a cold start on Cloud Run)
PREDICT_TIMEOUT = 300
READY_TIMEOUT = 300


class CheckFailed(Exception):
    pass


def log(message):
    line = f"[{datetime.datetime.now(datetime.UTC):%Y-%m-%d %H:%M:%S UTC}] {message}"
    print(line, flush=True)
    with LOG.open("a", encoding="utf-8") as f:
        f.write(line + "\n")


def request(method, path, *, json_body=None, fields=None, photo=None, timeout=120):
    """(status, parsed JSON, X-Request-ID) for one API call; fields/photo send multipart form data."""
    headers, data = {}, None
    if json_body is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(json_body).encode()
    elif photo is not None:
        boundary = uuid.uuid4().hex
        parts = [
            f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode()
            for name, value in (fields or {}).items()
        ]
        parts.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{photo.name}"\r\n'
            f"Content-Type: image/jpeg\r\n\r\n".encode()
            + photo.read_bytes()
            + b"\r\n"
        )
        data = b"".join(parts) + f"--{boundary}--\r\n".encode()
        headers["Content-Type"] = f"multipart/form-data; boundary={boundary}"
    req = urllib.request.Request(API + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            return response.status, json.loads(response.read() or b"null"), response.headers.get("X-Request-ID")
    except urllib.error.HTTPError as error:
        body = error.read().decode(errors="replace")[:500]
        raise CheckFailed(f"{method} {path} returned {error.code}: {body}") from None
    except (urllib.error.URLError, TimeoutError) as error:
        raise CheckFailed(f"{method} {path} failed: {error}") from None


def step(name, method, path, **kwargs):
    started = time.monotonic()
    _, body, request_id = request(method, path, **kwargs)
    (OUT / f"{name}.json").write_text(json.dumps(body, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    log(
        f"{method} {path}: {time.monotonic() - started:.1f} s"
        + (f", request {request_id}" if request_id else "")
        + f" -> output/{name}.json"
    )
    return body


def require(condition, message):
    if not condition:
        raise CheckFailed(message)


def wait_until_ready():
    deadline = time.monotonic() + READY_TIMEOUT
    while True:
        try:
            request("GET", "/health", timeout=10)
            return
        except CheckFailed as error:
            if time.monotonic() > deadline:
                raise CheckFailed(f"the API isn't up after {READY_TIMEOUT} s: {error}") from error
            time.sleep(5)


def species_name(prediction):
    """What the web app calls the species (main.js speciesName): the common name, else the scientific."""
    name = prediction.get("common_name") or prediction.get("scientific_name") or prediction["species"]
    return name.replace("_", " ")


def check_answer(chat, label):
    answer, sources = chat.get("answer", ""), chat.get("sources", [])
    require(answer.strip(), f"{label}: empty answer")
    require("placeholder" not in answer.lower(), f"{label}: the API returned a placeholder answer")
    require(sources, f"{label}: the answer cites no sources")
    require(re.search(r"\[\d+\]", answer), f"{label}: the answer has no [n] citations")
    log(
        f"{label}: {len(answer)} characters, sources: "
        + "; ".join(f"{s['state']}: {s['title']}" + (f", {s['section']}" if s.get("section") else "") for s in sources)
    )


def main():
    OUT.mkdir(exist_ok=True)
    LOG.parent.mkdir(exist_ok=True)
    LOG.write_text("", encoding="utf-8")
    log(
        f"Pipeline check against {API} with {PHOTO.name} ({PHOTO.stat().st_size // 1024} KB), "
        f"caught in {JURISDICTION['jurisdiction']} (true species: black crappie, {EXPECTED})"
    )
    wait_until_ready()

    # 1. Where it was caught: the angler's choice from the list
    location = step(
        "locate", "POST", "/locate", json_body={**JURISDICTION, "client_date": datetime.date.today().isoformat()}
    )
    require(
        location.get("jurisdiction") == JURISDICTION["jurisdiction"] and location.get("kind") == KIND,
        f"/locate: expected {JURISDICTION['jurisdiction']} ({KIND}), got {location}",
    )

    # 2. The auto-crop preview (optional in the app: it carries on when the detector is off)
    detection = step("detect", "POST", "/detect", photo=PHOTO)
    require("enabled" in detection and "found" in detection, f"/detect: unexpected response {detection}")
    log(
        f"/detect: enabled={detection['enabled']}, found={detection['found']}, box={detection.get('box')}, "
        f"confidence={detection.get('confidence')}"
    )

    # 3. Identify the fish, favouring the species found there
    prediction = step(
        "predict",
        "POST",
        "/predict",
        photo=PHOTO,
        fields={"jurisdiction": location["jurisdiction"]},
        timeout=PREDICT_TIMEOUT,
    )
    for field in ("species", "confidence", "confirmed", "rag_keys", "top_k"):
        require(field in prediction, f"/predict: no {field!r} in {prediction}")
    log(
        f"/predict: {prediction.get('scientific_name')} ({prediction['species']}), confidence "
        f"{prediction['confidence']:.2f}, confirmed={prediction['confirmed']}, model {prediction.get('model')}"
    )
    if prediction["confirmed"]:
        require(
            prediction.get("scientific_name") == EXPECTED,
            f"/predict: confidently identified as {prediction.get('scientific_name')}, not {EXPECTED}",
        )
    else:
        # The app shows the guesses and the angler picks one; pick the right one if it's there
        guess = next((g for g in prediction["top_k"] if g.get("scientific_name") == EXPECTED), None)
        require(guess, f"/predict: not confirmed, and {EXPECTED} isn't among the guesses")
        log(f"/predict: not confirmed; {EXPECTED} is among the guesses, continuing with it")
        prediction = {**prediction, **guess}
    species = species_name(prediction)

    # 4. The first answer after the photo: no question, the species and where it was caught
    where = {key: location.get(key) for key in ("jurisdiction", "kind", "nearest_state", "catch_date")}
    first = step(
        "chat_first",
        "POST",
        "/chat",
        json_body={
            "message": None,
            "species": species,
            "rag_keys": prediction.get("rag_keys", []),
            "history": [],
            "location": where,
        },
    )
    check_answer(first, "first answer")

    # 5. A follow-up question, with the conversation so far
    question = QUESTION.format(species=species)
    log(f"Question: {question}")
    followup = step(
        "chat_question",
        "POST",
        "/chat",
        json_body={
            "message": question,
            "species": species,
            "rag_keys": prediction.get("rag_keys", []),
            "history": [{"role": "bot", "text": first["answer"]}],
            "location": where,
        },
    )
    check_answer(followup, "follow-up answer")

    log("PASSED: outputs written to pipeline/output/")


if __name__ == "__main__":
    try:
        main()
    except CheckFailed as error:
        log(f"FAILED: {error}")
        sys.exit(1)
