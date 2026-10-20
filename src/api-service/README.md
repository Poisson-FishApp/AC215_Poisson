# Poisson API Service

FastAPI backend that the frontend (`src/frontend`) talks to. `/predict` forwards the photo to the CNN server (`src/cnn-deploy`). **`/chat` still returns placeholder answers**; the RAG pipeline (`src/llm-rag`) is not connected yet.

## Run it

From this folder:

```bash
sh docker-shell.sh
```

This runs `docker compose up --build api-service` with the root `docker-compose.yml`: it builds the image, mounts this folder into it, and serves the API at http://localhost:9000 with auto-reload, so code edits apply on save. ChromaDB and `cnn-deploy` start too (`cnn-deploy` needs `data-service-account.json` in `../secrets` and a trained model in the bucket; see the root README). Stop it with Ctrl+C.

Interactive API docs (try the endpoints in the browser): http://localhost:9000/docs

To run it together with the frontend, use `sh docker-shell.sh` in `src/frontend` instead (or `docker compose up --build` from the repo root) and open http://localhost:8080.

## Endpoints

| Method | Path | Request | Response |
|---|---|---|---|
| `GET` | `/health` | | `{"status": "ok"}` |
| `POST` | `/predict` | form data, field `file`: the fish photo | `{"species": str, "confidence": float}` |
| `POST` | `/chat` | JSON `{"message": str or null, "species": str or null, "history": [{"role": "user" or "bot", "text": str}]}` | `{"answer": str, "sources": [{"state", "title", "section", "link"}]}` |

`/predict`:

| Situation | Status |
|---|---|
| Prediction succeeded | `200`, `species` is a class name from the model's `labels.json` (e.g. `mahi_mahi`, `non_fish`) |
| The upload isn't an image (by content type) or is empty | `400` |
| `cnn-deploy` couldn't decode the image | `400`, with cnn-deploy's message |
| `cnn-deploy` isn't reachable (still loading the model, or down) | `503` "The fish identifier is not available right now" |
| `cnn-deploy` returned any other error | `502` |

`cnn-deploy` also returns `top_k` and `model`; the response model keeps only `species` and `confidence`, which is what the frontend expects. The address comes from `CNN_DEPLOY_URL` (default `http://cnn-deploy:8001`, set in the root `docker-compose.yml`).

`/chat`:

- `message: null` is the first answer after a photo: species plus its regulations. It needs a `species` (`400` otherwise).
- `answer` cites sources as `[1]`, `[2]`, ... in the order of `sources`, like `src/llm-rag/cli.py --chat`.
- For now the answer and the single source are placeholders, clearly marked as such.

The request and response models are in `api/main.py`.

## CORS

Browsers only let the frontend call a different port if the API allows it. Allowed origins come from `ALLOWED_ORIGINS` (comma-separated), set in the root `docker-compose.yml` to `http://localhost:8080,http://127.0.0.1:8080`. When the app runs somewhere else (e.g. a GCP VM), set `ALLOWED_ORIGINS` to the address the page is opened from; `docker-compose.gcp.yml` reads it from a `.env` file at the repo root.

## Tests

`tests/test_api.py` checks each endpoint returns the shapes the frontend expects, rejects bad input, returns `503` when `cnn-deploy` is down (the call to it is stubbed, so no model server is needed), and allows CORS from the frontend. From this folder:

```bash
docker build -t poisson-api-service .
```

```bash
docker run --rm poisson-api-service pytest -q
```

## Next steps

- `/chat`: use the llm-rag retrieval and prompt (`retrieve()`, labeled excerpts, cited sources) against ChromaDB, which is already on the same Docker network as this service.
