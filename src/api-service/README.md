# Poisson API Service

FastAPI backend that the frontend (`src/frontend`) talks to. **For now it returns placeholder answers**; the CNN (`src/cnn-training`) and the RAG pipeline (`src/llm-rag`) are not connected yet.

## Run it

From this folder:

```bash
sh docker-shell.sh
```

This runs `docker compose up --build api-service` with the root `docker-compose.yml`: it builds the image, mounts this folder into it, and serves the API at http://localhost:9000 with auto-reload, so code edits apply on save. ChromaDB starts too. Stop it with Ctrl+C.

Interactive API docs (try the endpoints in the browser): http://localhost:9000/docs

To run it together with the frontend, use `sh docker-shell.sh` in `src/frontend` instead (or `docker compose up --build` from the repo root) and open http://localhost:8080. The frontend's `api.js` calls this service at `http://localhost:9000`.

## Endpoints

| Method | Path | Request | Response |
|---|---|---|---|
| `GET` | `/health` | | `{"status": "ok"}` |
| `POST` | `/predict` | form data, field `file`: the fish photo | `{"species": str, "confidence": float}` |
| `POST` | `/chat` | JSON `{"message": str or null, "species": str or null, "history": [{"role": "user" or "bot", "text": str}]}` | `{"answer": str, "sources": [{"state", "title", "section", "link"}]}` |

- `/predict` rejects files that aren't images (400).
- `/chat` with `message: null` is the first answer after a photo: species plus its regulations. It needs a `species` (400 otherwise).
- `answer` cites sources as `[1]`, `[2]`, ... in the order of `sources`, like `src/llm-rag/cli.py --chat`.

The request and response models are in `api/main.py`.

## CORS

Browsers only let the frontend (http://localhost:8080) call a different port if the API allows it. Allowed origins come from `ALLOWED_ORIGINS` (comma-separated), set in the root `docker-compose.yml` (default in code: `http://localhost:8080,http://127.0.0.1:8080`). Add the frontend's address there when it's deployed somewhere else.

## Tests

Inside the container (or any environment with the dev dependencies):

```bash
pytest
```

`tests/test_api.py` checks each endpoint returns the shapes the frontend expects, rejects bad input, and allows CORS from the frontend.

## Next steps

- `/predict`: load the trained CNN and return the top species and its probability.
- `/chat`: use the llm-rag retrieval and prompt (`retrieve()`, labeled excerpts, cited sources) against ChromaDB, with this service on the same Docker network as ChromaDB.
