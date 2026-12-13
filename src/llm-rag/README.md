# Regulation RAG

Answers questions about US recreational fishing regulations with cited sources. The pipeline downloads federal (eCFR Title 50) and state regulation documents, splits them into chunks, tags the chunks with the fish species they name, embeds them with Gemini and loads them into ChromaDB. The same retrieval and answer code serves the command line (`cli.py --chat`) and the app, through a small server (`rag_service.py`, service `rag-service`) that api-service's `/chat` forwards to.

## How it works

```
regional_regulations.csv ─┐                  ┌─ extract species ─ resolve species (ITIS) ─┐
eCFR API (Title 50) ──────┴─ download ─ chunk ┤                                            ├─ load ChromaDB ─ query / chat
                                              └─ embed (gemini-embedding-001) ─────────────┘
```

| Stage | Command | Code |
|---|---|---|
| Find documents (optional) | `--discover`, `--apply` | `regs_data_input/discover_*.py` |
| Download | `--download` | `regs_data_input/title50download.py`, `regional_regs_download.py` |
| Chunk | `--chunk` | `chunking.py` |
| Extract and resolve species | `--extract-species`, `--resolve-species` | `species_extract.py`, `species_resolve.py` |
| Embed, load | `--embed`, `--load` (or `--pipeline` = chunk + embed + load) | `cli.py`, `species_tags.py` |
| Query, chat | `--query`, `--chat` | `chat.py` |
| Publish the index for rag-service | `--upload-species`, `--publish-index` | `rag_index.py` |

Documents and species data are versioned with DVC; a monthly Cloud Run Job (`refresh.py`) runs the whole flow and opens a pull request with the result.

## Input data

The documents live in `gs://rag-regulation-docs/docs/`, not in git, and are versioned with DVC ([Data versioning with DVC](#data-versioning-with-dvc)):

```
gs://rag-regulation-docs/
├── docs/                       # latest documents, mounted at src/llm-rag/docs/ in the container
│   ├── title50/                # section-*.txt + title50metadata.csv
│   └── regional_regulations/   # one .txt per regional document + manifest.csv
├── species/                    # published species lists (read by rag-service)
├── chromadb/                   # published indexes and LATEST
└── dvc_store/                  # DVC remote
```

`python cli.py --download` fetches both document sets straight into the bucket.

### Title 50

`regs_data_input/title50download.py` downloads the fishing-related Parts of eCFR Title 50 through the eCFR API, one Markdown file per section (about 1,300 of 3,200 sections):

| Parts | Contents |
|---|---|
| 600-699 (Chapter VI) | Federal fishery management: general provisions (600), Gulf/South Atlantic/Caribbean (622), Atlantic highly migratory species (635), Northeast (648), West Coast (660), Western Pacific (665), Alaska (679, 680), Atlantic coastal (697) |
| 32 | Hunting and fishing on national wildlife refuges |
| 300 | International fisheries, incl. Pacific halibut sport fishing |
| 223, 224 | Threatened and endangered marine and anadromous species |

The selection is set by `TITLE50_CHAPTERS` / `TITLE50_PARTS` at the top of the script; every non-reserved Part in a listed chapter is included. The script also writes `title50metadata.csv` (section number, heading, Part) and deletes sections no longer in the eCFR.

### State documents

`regs_data_input/regional_regs_download.py` scrapes the PDFs and web pages listed in [`regs_data_input/regional_regulations.csv`](regs_data_input/regional_regulations.csv) into `docs/regional_regulations/`. To add or remove a document, edit that CSV (or let the discovery agent propose changes) and run `--download` again.

- PDFs are converted with `pymupdf4llm` (page headers and footers removed), web pages with `trafilatura`, both to Markdown so headings and tables survive chunking.
- Optional `doc_type`, `water_type` and `season` columns are copied into every chunk's metadata.
- `manifest.csv` records each document's status, text hash, `ETag`/`Last-Modified` and what changed. Reruns send the previous `ETag`/`Last-Modified`, skip unchanged files, and keep the previous copy if a URL fails.

The documents vary in quality: many have tables and irregular formatting that are hard to parse.

### Discovery agent

A Gemini agent can browse each state's official agency sites and propose rows for `regional_regulations.csv`:

```bash
python cli.py --discover --states Georgia "New York"   # omit --states for every state in state_agencies.csv
# review regs_data_input/candidates.csv, set approve to "yes" on the changes to make
python cli.py --apply
python cli.py --download && python cli.py --pipeline
```

- [`regs_data_input/state_agencies.csv`](regs_data_input/state_agencies.csv) lists each state's agency, the domains the agent may use (`allowed_domains`, enforced in code, including after redirects) and a starting page. A domain with a path (`eregulations.com/georgia`) allows only that part of the site.
- Sources are government sites, plus eRegulations for the 16 states whose agencies publish their official guides there. Where an agency blocks automated clients, the starting page is another official source (the partner guide, or the state's published rules). Kansas has no source the tools can read; add its documents by hand.
- Arizona, Maine, Massachusetts, Nebraska, New Jersey and Ohio only have eRegulations pages that don't say they are published with the agency. These are listed in `review_only_domains`: the agent may use them, but their documents are never pre-approved.
- The agent (`discover_agent.py`) can search the allowed domains, list a page's links, inspect a document and submit it (only after inspecting it). Every tool call is saved to `outputs/discover/<state>.json`. `--max-steps` sets its turns per state (default 20).
- `discover_review.py` checks each submission without the LLM (it downloads, has at least 500 characters, is not an edition older than last year, is not a duplicate), has Gemini judge the rest, and compares them with the curated rows: `unchanged`, `moved`, `replaced`, `new`, and curated rows that are `missing` or `dead`.
- Valid changes with judge confidence of at least 0.8 are pre-approved; `missing`/`dead` rows and editions matched only by title never are. `--apply` makes the approved changes and removes them from `candidates.csv`.
- Sites that refuse automated clients are reported as `blocked`, not worked around.

## Running the pipeline

The container is the `llm-rag-cli` service in the root `docker-compose.yml`. It needs `../secrets/llm-service-account.json` with Vertex AI User and Storage Admin on the `rag-regulation-docs` bucket; override the project or bucket with `GCP_PROJECT` / `RAG_BUCKET_NAME`.

```bash
sh docker-shell.sh              # open a shell in the container
sh docker-shell.sh --pipeline   # same, and run chunk -> embed -> load first
```

- On startup the container mounts `gs://rag-regulation-docs/docs/` at `src/llm-rag/docs/` with `gcsfuse` (hence `privileged: true`). The mount exists only inside the container.
- The whole repo is mounted at `/poisson` and the container works in `/poisson/src/llm-rag`, so DVC finds `.git` and code edits apply without a rebuild.
- ChromaDB (`chromadb/chroma:1.1.0`, port 8000) starts with it and stores its data in `docker-volumes/chromadb`, so the index survives restarts. The client in `pyproject.toml` is pinned to the same version.

The full flow, from new documents to the deployed chat:

1. `python cli.py --download`, then version the documents ([Data versioning with DVC](#data-versioning-with-dvc)).
2. Species tags: `dvc pull species` if the chunks haven't changed; otherwise `--chunk`, `--extract-species` and `--resolve-species`, then version `species/`.
3. `python cli.py --pipeline`: chunk, embed and load into ChromaDB with the species tags.
4. `python cli.py --chat`: check the answers.
5. `python cli.py --upload-species --publish-index`, then deploy rag-service with the new index (root README, [Deploying to Cloud Run](../../README.md#deploying-to-cloud-run)).

The [scheduled refresh](#scheduled-refresh-cloud-run-job) runs every step except the human check. Example runs: [`logs/pipeline_run.log`](logs/pipeline_run.log) (a full `--pipeline` run), [`logs/retrieval_example1.log`](logs/retrieval_example1.log) and [`logs/retrieval_example2.log`](logs/retrieval_example2.log) (`--chat` sessions).

### Chunk

`python cli.py --chunk` (`chunking.py`):

- Cleans each document (table-of-contents leaders, `<br>` tags, bold/italic markers), splits it by Markdown heading into sections, then splits text into ~1,600-character chunks with 200 characters of overlap and tables into groups of up to 20 rows, repeating the header row in each.
- Merges tiny chunks and heading-only sections into neighbours.
- Starts every chunk with its state, document title and a `Section:` line, so they are part of both the embedding and what the LLM sees:
  ```
  Federal – 50 CFR PART 622—FISHERIES OF THE CARIBBEAN, GULF OF AMERICA, AND SOUTH ATLANTIC
  Section: § 622.37 Size limits.

  All size limits in this section are minimum size limits ...
  ```
- Writes JSONL files to `outputs/`, leaves unchanged files untouched, and deletes chunk and embedding files of removed documents.

### Extract species

`python cli.py --extract-species [--states Georgia Florida]` (`species_extract.py`) sends each regional document's chunks to Gemini in numbered batches of 20 and gets back every species or species group they name: the name as written, a scientific name only if the text prints one, group members, and the context (`regulated`, `invasive` or `other`). Title 50 chunks are not tagged; federal rules are found through the unfiltered half of the search.

Answers are saved per document to `species/mentions/mentions-<doc>.json` with a fingerprint of the chunk texts, and documents whose chunks and prompt haven't changed are skipped. All answers are combined into `species/species_mentions.csv`, one row per normalized name.

### Resolve species

`python cli.py --resolve-species` (`species_resolve.py`) turns the names some state regulates or bans as invasive into species, using the first match of:

1. [`regs_data_input/species_aliases.csv`](regs_data_input/species_aliases.csv), for that state, then for every state;
2. a scientific name printed in the regulations, looked up in [ITIS](https://www.itis.gov/);
3. an exact ITIS common-name match (with the group name tried first for one-word names, and the singular for plurals).

Outdated names map to the accepted one and subspecies to their species; only fish and shellfish are kept; same-named species are resolved to the one ITIS records in the US. ITIS answers are cached in `outputs/species/itis_cache.json`.

| Output | Contents |
|---|---|
| `species/species.csv` | One row per species: `class_key`, common and scientific name, ITIS TSN, kind, states, names used, groups. The zero-shot classifier's class list |
| `species/species_names.csv` | Which species each state's names resolve to; `--load` uses it to tag chunks |
| `species/species_review.csv` | Names needing a decision: ambiguous, no ITIS match, genus-only, aliases suggested by the text, dropped non-fish |

To review, don't edit `species.csv` (it is regenerated); add rows to `species_aliases.csv` and rerun:

```
state,name,scientific_name,note
,mahi mahi,Coryphaena hippurus,Common name for dolphinfish
Texas,redfish,Sciaenops ocellatus,Texas Parks & Wildlife: red drum
,virginia,none,Fragment of a table row, not a species
```

An empty `state` applies everywhere. Names are compared ignoring case, hyphens, apostrophes, the ʻokina and macrons. `scientific_name` can be any ITIS rank (use a genus or higher only when the rules treat the group alike) or `none` to drop the name. Record the source in `note`.

`python cli.py --upload-species` copies `species/*.csv` to `gs://rag-regulation-docs/species/`. Version every list you keep ([Create a species version](#create-a-species-version)); a new list changes the classifier's classes, so rebuild them in `src/zero-shot` (`--classes`).

### Embed and load

`python cli.py --embed` embeds every chunk with `gemini-embedding-001` on Vertex AI (256 dimensions, `RETRIEVAL_DOCUMENT`; questions use `RETRIEVAL_QUERY`) into `outputs/embeddings-*.jsonl`. Batches are retried with growing waits; a file is skipped unless its chunks or embedding settings changed, so a rerun resumes where it stopped.

`python cli.py --load` recreates the `chunks-collection` collection (cosine distance) with the embeddings and metadata (`doc`, `state`, `title`, `link`, `section`), and tags each regional chunk with the species it names (`sp_largemouth_bass: true`, keys from `species.csv`'s `class_key`). Tags come from `species/mentions/` and `species_names.csv`; a document's mentions are used only if their fingerprint matches its current chunks. Without them the chunks load untagged, with a warning.

### Query and chat

`python cli.py --query` prints the 5 chunks closest to a question, without an LLM, so you can see what the model will be given. `python cli.py --chat` retrieves 10 and answers with `gemini-3.1-flash-lite`. Both default to "Do I need to release a largemouth bass that I caught from Lake Lanier in Georgia?" and share `retrieve()` / `answer()` in `chat.py` with the chat server.

- **State filter:** if the question names a state or territory (full name), only that state's and federal documents are searched; otherwise everything is. The search doesn't know which state a lake is in.
- **Species preference:** if the question names a species from `species.csv` (common name or a multi-word regulation name), or `--species <class_key>` is given, up to half the results are chunks tagged with it and the rest come from the unfiltered search, so general rules (licenses, gear, closed waters) still come through.
- **Prompt:** chunks are numbered and labeled with state, title, section and link. `SYSTEM_INSTRUCTION` has the model answer as Poisson, a friendly fishing buddy: brief, citing each fact with one or two entries like `[3]`, keeping states apart, saying whether a rule is state or federal, and ignoring entries that don't apply. A question about a state with no documents gets a note saying so.
- **First answer after a photo** (no question) follows `FIRST_ANSWER_FORMAT`: the fish's name, then **Keep it?**, **Size**, **Bag limit** and **Season** with citations, leaving out lines the documents don't cover.
- **Sources:** one per cited document, renumbered in the order the answer cites them, with runs of citations cut to `MAX_CITATIONS_PER_FACT` (2).

## Chat server (the app's /chat)

`rag_service.py` serves `answer()` over HTTP on port 8005. `docker compose up` starts it as `rag-service` (image `Dockerfile.rag-service`, the same one Cloud Run runs, with this folder mounted and `--reload`). Locally it answers from the ChromaDB server, so build the index with `--pipeline` first.

| Endpoint | Request | Response |
|---|---|---|
| `GET /health` | | `{"status": "ok", "chromadb": true, "chunks": 12528, "index": "index_..."}` (`index` in embedded mode); `chromadb: false` while ChromaDB is down or empty |
| `POST /chat` | JSON `{"question", "species", "rag_keys", "location", "history"}` | `{"answer", "sources": [{"state", "title", "section", "link"}]}`; `400` with neither question nor species, `422` over the `MAX_*` size limits in `rag_config.py`, `503` if ChromaDB is unreachable, `502` if Gemini fails |

- **`question`**: the angler's question; `null` for the first answer after a photo.
- **`rag_keys`**: the classifier's keys (e.g. `["dolphin"]`) select species-tagged chunks and tell the LLM which fish the photo shows. Without keys, `species` is matched like a name in a question.
- **`location`** (location-service's `jurisdiction`, `kind`, `nearest_state`, `catch_date`): a state searches that state and federal documents; federal waters search federal documents and the nearest state; outside US waters returns a fixed answer without calling Gemini. A state named in the question wins. The catch date goes into the prompt for seasons.
- **`history`**: the last `HISTORY_TURNS` messages go into the prompt for follow-ups.

Species lists are loaded at startup (from the index archive in embedded mode, otherwise from `gs://rag-regulation-docs/species/` unless `species/` already has them).

### Embedded index (Cloud Run)

Cloud Run keeps no disk, so rag-service can open the index in-process instead of using a ChromaDB server. The index is read-only, so every instance holds its own copy.

1. **Publish** after `--pipeline`, inside the llm-rag container: `python cli.py --publish-index`. It builds the index from `outputs/embeddings-*.jsonl` (about 2.5 minutes) into `outputs/index/` and uploads it (only the local build without `GCS_BUCKET_NAME`):
   ```
   gs://rag-regulation-docs/chromadb/index_<timestamp>/index.tar.gz   the index (~150 MB unpacked) with the species lists it was tagged with
   gs://rag-regulation-docs/chromadb/index_<timestamp>/index.json     chromadb version, embedding settings, chunk counts per state, docs.dvc and species.dvc hashes
   gs://rag-regulation-docs/chromadb/LATEST                           the newest index's name
   ```
   Run `dvc pull species` first so the index gets species tags.
2. **Serve** with `CHROMADB_PATH` (e.g. `/tmp/chromadb`) and `RAG_INDEX` (`latest`, or a pinned `index_<timestamp>` for anything users see). rag-service downloads the index at startup, reports it in `/health`, and refuses to start if it was built with another chromadb version or other embedding settings. `deploy.sh` sets both and pins `RAG_INDEX`. Memory: about 350 MB plus the index.

To try embedded mode locally with `outputs/index/`, from the repo root:

```bash
docker run --rm -p 8005:8005 -v "$(pwd)/src/llm-rag:/app" -v "$(pwd)/../secrets:/secrets:ro" -e GOOGLE_APPLICATION_CREDENTIALS=/secrets/llm-service-account.json -e GCP_PROJECT=ac215-poisson -e CHROMADB_PATH=/app/outputs/index rag-service
```

Try it (either mode):

```bash
curl -s localhost:8005/chat -H 'Content-Type: application/json' -d '{"question": null, "species": "dolphin", "rag_keys": ["dolphin"], "location": {"jurisdiction": "Federal - Gulf", "kind": "federal", "nearest_state": "Florida", "catch_date": "2026-11-08"}}'
```

## Tuning the RAG

Every tunable setting is in [`rag_config.py`](rag_config.py): models and temperature, the system instruction, chunk sizes, embedding model and dimension, the collection, and retrieval counts. The repo is mounted into the container, so edits apply on the next `python cli.py ...` without a rebuild.

| You change | Then run |
|---|---|
| Chunking (`CHUNK_CHARS`, `OVERLAP_CHARS`, `MIN_CHARS`, `TABLE_ROWS`, `SECTION_LEVELS`, `SEPARATORS`) | `python cli.py --pipeline`; only changed chunks are re-embedded |
| `EMBEDDING_MODEL`, `EMBEDDING_DIMENSION`, `DOCUMENT_TASK_TYPE` / `QUERY_TASK_TYPE` | `python cli.py --embed --load`; everything is re-embedded (Vertex AI cost) |
| Anything that changes the index (chunking, embedding, documents, species tags) | Also `python cli.py --publish-index`, set `RAG_INDEX` in `deploy.sh` to the new index and run `./deploy.sh rag-service` |
| Retrieval (`QUERY_N_RESULTS`, `CHAT_N_RESULTS`, `SPECIES_FRACTION`), history (`HISTORY_TURNS`, `HISTORY_TURN_CHARS`), generation (`GENERATIVE_MODEL`, `TEMPERATURE`, `SYSTEM_INSTRUCTION`) | Nothing: used on the next `--query` / `--chat`; rag-service reloads on save |

Download settings stay with their downloaders (e.g. `TITLE50_PARTS`), and the discovery agent's limits in `regs_data_input/discover_*.py`.

## Data versioning with DVC

`gs://rag-regulation-docs/docs/` always holds the latest download. DVC stores versions of `docs/` and `species/` in `gs://rag-regulation-docs/dvc_store/` (remote and settings in `.dvc/config`; the cache uses copies because `docs/` is a gcsfuse mount), and each version gets a Git tag, so every index can be traced to the exact data it was built from.

| Tags | Data | Latest |
|---|---|---|
| `rag_docs_v*` | `docs/` (`docs.dvc`) | `rag_docs_v6` |
| `species_v*` | `species/` (`species.dvc`): mentions, `species_mentions.csv`, `species.csv`, `species_names.csv`, `species_review.csv` | `species_v3` |

`rag_docs_v2` predates the move into `src/`, so its `docs.dvc` is at `llm-rag/docs.dvc`.

### Create a documents version

Inside the container, after `--download`:

```bash
dvc add docs     # hash every document and write docs.dvc
dvc push         # upload new and changed files to dvc_store
```

Outside the container, from the repo root, with the next version number:

```bash
git add src/llm-rag/docs.dvc src/llm-rag/.gitignore
git commit -m "Track RAG documents vN with DVC"
git tag -a rag_docs_vN -m "RAG documents vN: <what changed>"
git push --atomic origin main rag_docs_vN
```

### Create a species version

Inside the container, after `--extract-species` / `--resolve-species`:

```bash
python cli.py --upload-species
dvc add species
dvc push
```

Then commit `src/llm-rag/species.dvc` and tag it as above (`species_vN`, naming the documents version it came from in the tag message).

### Retrieve a version

```bash
git checkout rag_docs_v4   # outside the container
dvc pull                   # inside: restores docs/ (and species/) to that version
git checkout main          # outside, when done
```

`dvc pull` writes into `docs/`, which is the bucket, so it overwrites the latest documents. To copy an old version elsewhere instead: `dvc get . docs --rev rag_docs_v4 -o /tmp/docs_v4` (or `species --rev species_v2`).

## Scheduled refresh (Cloud Run Job)

`refresh.py` runs the whole flow, from finding documents to a published index, without a person, and stops before anything reaches users. On Cloud Run it is the `rag-refresh` job, started monthly by Cloud Scheduler. Its entry point, `refresh_job.sh`, clones the repo and runs `refresh.py` from the clone, so changes are made against the current `main`.

| Step | What happens | Where it ends up |
|---|---|---|
| inputs | `dvc pull docs species`; the chunks, embeddings and ITIS cache from earlier runs | `dvc_store/`, `gs://rag-regulation-docs/refresh/outputs/` |
| discover | the agent searches every state (30 turns each), the review writes `candidates.csv` | `refresh/runs/<timestamp>/discover/` |
| apply | only pre-approved changes (judge confidence ≥ 0.8); removals, title-only matches and review-only sources wait for a person | `regional_regulations.csv` |
| download | Title 50 and every listed regional document | `docs/` |
| species | re-chunk, extract species from changed documents only, resolve | `species/` |
| version | `dvc add docs species` | `docs.dvc`, `species.dvc` |
| index | embed changed chunks, build the index, run the gate; if it passes: `dvc push`, update `docs/`, publish | `chromadb/index_<timestamp>/` |
| PR | commit the CSVs, `.dvc` files and a report on `data-refresh/<timestamp>` and open a pull request | GitHub, `logs/refresh/<timestamp>.md` |

**The gate** (`check_index`) compares the new index with the published one (`chromadb/LATEST`) and refuses it if it is empty, has under 90% of the published chunks (`MIN_CHUNK_RATIO`), has no chunks for a state that had some, or lost its species tags. When it fails, nothing is published, pushed or committed, and the report goes to `refresh/runs/<timestamp>/report.md`. If the data is unchanged since the published index, nothing is published.

Example reports: [`logs/refresh/20261202T044159Z.md`](logs/refresh/20261202T044159Z.md), [`logs/refresh/20261202T150708Z.md`](logs/refresh/20261202T150708Z.md), [`logs/refresh/20261204T150723Z.md`](logs/refresh/20261204T150723Z.md).

**Promoting a refresh** (the PR body lists the exact commands):
1. Review the PR: documents added or replaced, per-state chunk changes, candidates and species names waiting for a decision.
2. Merge it and tag the merge commit with the proposed versions (`rag_docs_vN`, `species_vN`).
3. Set `RAG_INDEX` in `deploy.sh` to the new index and run `./deploy.sh rag-service`.

Candidates left in `candidates.csv` are approved by hand (`approve` = `yes`, `python cli.py --apply`) and picked up by the next run.

**One-time setup** (from the repo root, with `gcloud` logged in):

1. Create a fine-grained GitHub token for this repository only, with Contents and Pull requests set to read and write, and store it in Secret Manager (never in the repo):
   ```bash
   read -rs TOKEN && printf %s "$TOKEN" | gcloud secrets create rag-refresh-github-token --data-file=- --project ac215-poisson
   ```
2. Create the service account, then deploy the job and its schedule:
   ```bash
   ./deploy.sh setup                  # rag-refresh service account: Vertex AI, read/write on the RAG bucket
   ./deploy.sh rag-refresh            # build the pipeline image, deploy the job, grant it the secret
   ./deploy.sh rag-refresh-schedule   # Cloud Scheduler: REFRESH_SCHEDULE (default "0 6 1 * *", America/New_York)
   ```

**Running it by hand:**

```bash
gcloud run jobs execute rag-refresh --region us-central1 --project ac215-poisson   # a full run
gcloud run jobs execute rag-refresh --region us-central1 --project ac215-poisson \
    --update-env-vars "^@^REFRESH_STATES=Georgia,Ohio" --args refresh_job.sh,--dry-run  # a test: writes nothing
```

Options: `--states` (or `REFRESH_STATES`), `--max-steps` (or `REFRESH_MAX_STEPS`), `--skip-discover` (re-download and rebuild only), `--no-pr` (publish without a pull request) and `--dry-run` (build and check the index, write nothing). Locally, in the pipeline container (it clones your committed `main`):

```bash
docker compose run --rm --no-deps --entrypoint bash -e REFRESH_REPO_URL=/poisson -e REFRESH_BRANCH=main \
    -e GITHUB_REPO=Poisson-FishApp/AC215_Poisson llm-rag-cli refresh_job.sh --dry-run --states Georgia
```

**Cost** (estimates per full run): a few dollars to about $20 in Gemini calls, mostly the agent's grounded searches, plus species extraction and embeddings for changed documents only; the job itself (2 vCPU for a few hours) is well under $1. To pause it: `gcloud scheduler jobs pause rag-refresh-schedule --location us-central1 --project ac215-poisson`.

**Limits:** coverage depends on what agencies publish in a form the tools can read; new states bring species names that wait in `species_review.csv` if ITIS can't resolve them; the classifier's classes only change when a zero-shot release is rebuilt from a new species version.

## Tests

- `tests/unit/`: the discovery agent, its tools, review and apply; change detection in the regional download; the chat (state and species filtering, location handling, citations, first-answer format); species-tag fingerprints; the refresh job (the gate, bucket sync, report, GitHub calls, and whole runs with stand-ins for the pipeline, bucket, DVC, Git and GitHub).
- `tests/integration/`: `rag_service.py` over HTTP (`/chat`, `/health`, size limits); the embedded index (publish and fetch with a stand-in bucket, a real in-process ChromaDB, rejecting mismatched versions and unsafe archives); the live agency websites (opt-in).

Gemini, ChromaDB and the websites are faked (`tests/conftest.py`, `tests/chat_fakes.py`), so the tests need no credentials. Run from this folder with uv, inside the container, or from the repo root with `docker compose run --rm --no-deps llm-rag-cli python -m pytest -q`:

```bash
uv run pytest -q                          # offline tests, a few seconds
uv run pytest tests/unit -v               # one level
uv run pytest --cov --cov-report=term     # with coverage ([tool.coverage.run] in pyproject.toml)
RUN_NETWORK_TESTS=1 uv run pytest -q -rs  # also check every entry_url in state_agencies.csv against the live sites (~1 min)
```

The live tests skip sites that block automated clients and fail on anything else (such as a 404, or a site that is temporarily down). CI runs `docker build -f Dockerfile.rag-service --target test -t poisson-rag-service:test . && docker run --rm poisson-rag-service:test`. More in [docs/testing.md](../../docs/testing.md).

---

Adapted from https://github.com/dlops-io/llm-rag
