# RAG Pipeline for answering questions about recreational fishing regulations in the US

Downloads federal and state fishing regulations, splits them into chunks, embeds them with Gemini, loads them into ChromaDB, and answers questions with cited sources: from the command line (`cli.py --chat`), and for the app through a small server (`rag_service.py`, compose service `rag-service`) that the API service's `/chat` forwards to. See [Chat server](#chat-server-the-apps-chat).

## Tuning the RAG

Every tunable setting is in [`rag_config.py`](rag_config.py): the Gemini models and temperature, the system instruction, chunk sizes, embedding model, dimension and batching, the ChromaDB collection, and how many chunks `--query` and `--chat` retrieve (and what share of them must be tagged with the species). The repo is mounted into the container, so an edit applies on the next `python cli.py ...` without a rebuild.

| You change | Then run |
|---|---|
| Chunking (`CHUNK_CHARS`, `OVERLAP_CHARS`, `MIN_CHARS`, `TABLE_ROWS`, `SECTION_LEVELS`, `SEPARATORS`) | `python cli.py --pipeline`; only chunks that changed are re-embedded |
| `EMBEDDING_MODEL`, `EMBEDDING_DIMENSION`, `DOCUMENT_TASK_TYPE` / `QUERY_TASK_TYPE` | `python cli.py --embed --load`; every file is re-embedded (Vertex AI cost) |
| Anything that changes the index (chunking, embedding, new documents or species tags) | Also `python cli.py --publish-index`, then deploy it: the deployed `rag-service` is pinned to `RAG_INDEX`, so set it to the new index and run `./deploy.sh rag-service` |
| Retrieval (`QUERY_N_RESULTS`, `CHAT_N_RESULTS`, `SPECIES_FRACTION`), conversation (`HISTORY_TURNS`, `HISTORY_TURN_CHARS`) or generation (`GENERATIVE_MODEL`, `TEMPERATURE`, `SYSTEM_INSTRUCTION`) | Nothing: used on the next `--query` / `--chat`. `rag-service` runs with `--reload`, so it restarts itself when the file is saved |

Download settings stay with their downloaders (e.g. `TITLE50_PARTS` in `regs_data_input/title50download.py`), and the discovery agent's limits in `regs_data_input/discover_*.py`.

## 0. Input Data

The documents live in the GCS bucket `gs://rag-regulation-docs/docs/` and are versioned with DVC (see [Data Versioning with DVC](#2-data-versioning-with-dvc)). They are not stored in git.

```
gs://rag-regulation-docs/
├── docs/                       # latest documents, mounted at src/llm-rag/docs/ in the container
│   ├── title50/                # section-*.txt + title50metadata.csv
│   └── regional_regulations/   # one .txt per regional document + manifest.csv
└── dvc_store/                  # DVC remote: every committed version of docs/
```

Download both sets of documents straight into the bucket from inside the container:

```bash
python cli.py --download
```

### a) Title 50 Documents

`regs_data_input/title50download.py` downloads the fishing-related Parts of eCFR Title 50 with the eCFR API into `docs/title50/`, one `section-<number>.txt` per section (about 1,300 of Title 50's 3,200 sections):

| Parts | Contents |
|---|---|
| 600-699 (Chapter VI) | Federal fishery management: general provisions (600), Gulf/South Atlantic/Caribbean (622), Atlantic highly migratory species (635), Northeast (648), West Coast (660), Western Pacific (665), Alaska (679, 680), Atlantic coastal (697) |
| 32 | Hunting and fishing on national wildlife refuges |
| 300 | International fisheries, incl. Pacific halibut sport fishing |
| 223, 224 | Threatened and endangered marine and anadromous species |

The rest of Title 50 (endangered species lists, migratory birds, marine mammals, critical habitat, ...) is left out as off-topic. To change the selection, edit `TITLE50_CHAPTERS` / `TITLE50_PARTS` at the top of the script; every non-reserved Part in a listed chapter is included, so new Parts are picked up automatically. Each file is Markdown: the section heading as a `#` heading, one line per paragraph (`(a)`, `(b)`, ...), and tables as Markdown tables. The script also writes `title50metadata.csv` (file name, section number, heading, and the Part the section belongs to, e.g. "PART 622—FISHERIES OF THE CARIBBEAN, GULF OF AMERICA, AND SOUTH ATLANTIC"), and deletes sections that are no longer in the current eCFR.

### b) Regional Regulations Documents

`regs_data_input/regional_regs_download.py` scrapes the text from the PDFs or web pages linked in the `link` column of `regs_data_input/regional_regulations.csv` into `docs/regional_regulations/`: currently 77 state documents from 18 states plus two federal guides (Massachusetts and New Jersey are listed but have no documents). To add or remove a document, edit that CSV (or let the discovery agent propose changes, see [c)](#c-finding-documents-with-the-discovery-agent)) and run `--download` again.

- Documents are saved as Markdown, so headings and tables survive for the chunker. PDFs go through `pymupdf4llm.to_markdown` with page headers and footers removed; web pages through `trafilatura` with Markdown output.
- The optional `doc_type` (`complete-guide`, `regional`, `special-waters`, `species`, `admin-code`, `other`), `water_type` (`freshwater`, `saltwater`, `both`) and `season` columns are passed through to every chunk's metadata in ChromaDB. If only these change, `--embed` reuses the existing embeddings.
- `manifest.csv` records the state, title, URL, file name, metadata, download status, text hash, `ETag`/`Last-Modified` and what changed (`new`, `updated`, `unchanged`, `not modified`) for every row. `cli.py --chunk` uses it to label each chunk.
- Reruns send the previous `ETag`/`Last-Modified`, so servers that support it skip unchanged documents, and files whose text didn't change are not rewritten.
- If a URL fails, the previous copy of that document (if any) is kept.
- Characters that are not allowed in file names (`/`, `:`, ...) are replaced with `-`.

These documents are not comprehensive and quality varies: many include tables and irregular formatting that is hard to parse and chunk.

### c) Finding documents with the discovery agent

Instead of looking up links by hand, a Gemini agent can browse each state's official agency sites and propose rows for `regional_regulations.csv`:

```bash
python cli.py --discover --states Georgia "New York"   # omit --states for every row of state_agencies.csv
# review regs_data_input/candidates.csv, set approve to "yes" on the changes to make
python cli.py --apply
python cli.py --download && python cli.py --pipeline
```

- `regs_data_input/state_agencies.csv` lists each state's agency, the domains the agent may use (`allowed_domains`, enforced in code, including after redirects) and a starting page (`entry_url`). A domain with a path (`eregulations.com/georgia`) allows only that part of the site.
- **Sources are government sites, plus eRegulations for its partner states.** eRegulations publishes the official guides of 16 states with their agencies (its landing page names the agency, and several agencies link there): Alabama, Delaware, Georgia, Indiana, Louisiana, Maryland, Nevada, New York, North Carolina, Oklahoma, Oregon, South Carolina, Tennessee, Vermont, Virginia and Washington. Each may use only its own section, `eregulations.com/<state>`, and the guides' PDF folder. The agent is told to prefer the agency's own documents and never to submit both.
- **Where the agency blocks automated clients**, the starting page is another official source: the partner guide (Louisiana, Tennessee) or the state's published rules (New Hampshire: Fish and Game rules at gc.nh.gov). Kansas has no source the tools can read: its agency site blocks them, its rules site (sos.ks.gov) is a search form without links to the rules, and its eRegulations pages date from 2023. Add Kansas's documents by hand.
- **Review-only sources.** Arizona, Maine, Massachusetts, Nebraska, New Jersey and Ohio have no official source the tools can read (checked December 2026), so they start from their eRegulations guides, listed in `review_only_domains`. These pages don't say they're published with the agency, and some are dated: in December 2026, Massachusetts and New Jersey were updated in 2026, Arizona, Nebraska and Ohio mostly in 2025, and Maine in 2023 (the review rejects editions older than last year). The agent may use them, but the review **never pre-approves** a document from them: it waits in `candidates.csv`, with the judge's confidence and a note, until a person approves it. The Northern Mariana Islands' site doesn't respond.
- The agent (`discover_agent.py`) can search those domains, list a page's links, inspect a document (type, size, years mentioned, opening text) and submit it. It must inspect a URL before submitting it. Every tool call is saved to `outputs/discover/<state>.json`.
- `discover_review.py` checks each submission without the LLM (it downloads, has at least 500 characters, isn't an edition from before last year, isn't a duplicate), has Gemini judge the ones that pass, and compares them with the curated rows: `unchanged`, `moved` (same text, new URL), `replaced` (newer edition), `new`, and curated rows that are `missing` or `dead`.
- Valid changes with judge confidence of at least 0.8 come pre-approved; `missing` and `dead` rows, and editions matched only by title, never do. `--apply` makes the approved changes and removes them from `candidates.csv`.
- The agent searches without seeing the curated rows, so the summary (`found N of M curated documents`) measures how well it finds documents on its own.
- `--max-steps` sets the agent's turns per state (default 20; the refresh job uses 30). A state whose search fails is reported and skipped; its earlier rows in `candidates.csv` are kept.
- Sites that refuse automated clients (403, bot-protection challenges) are reported as `blocked`, not worked around: add those states' documents by hand.

To run all of this on a schedule, with the downloads, versioning and a new index, see [Scheduled refresh](#3-scheduled-refresh-cloud-run-job).

## 1. RAG Container

The container is defined in the root `docker-compose.yml` (service `llm-rag-cli`), which sets the project ID, bucket and key file, and mounts the secrets folder next to the repo (`../secrets`). Override the project or bucket with `GCP_PROJECT` / `RAG_BUCKET_NAME` in your shell or a root `.env` file.

The service account in `../secrets/llm-service-account.json` needs the Vertex AI User role (Gemini calls) and Storage Admin on the `rag-regulation-docs` bucket.

Run the container with

```bash
sh docker-shell.sh --pipeline
```

to start the chunking, embedding, and loading pipeline. If you do not want to automatically start the pipeline, just run

```bash
sh docker-shell.sh
```

Both open a shell in the container. On startup the container mounts `gs://rag-regulation-docs/docs/` at `src/llm-rag/docs/` with `gcsfuse`, so everything the scripts read from or write to `docs/` is in the bucket. A few notes:

- **`privileged: true`** in the root `docker-compose.yml` is required for `gcsfuse` (FUSE) to work inside the container.
- **The whole repo is mounted** at `/poisson`, and the container works in `/poisson/src/llm-rag`, so DVC can find `.git`. Code changes on your machine show up in the container immediately.
- **The mount only exists inside the container.** On your machine `src/llm-rag/docs/` stays empty.
- **ChromaDB** (`chromadb/chroma:1.1.0`, port 8000) starts with the container. The client in `pyproject.toml` is pinned to the same version; bump both together.

The full flow, from new documents to the deployed chat:

1. `python cli.py --download`: download the documents into the bucket, then version them (`dvc add docs`, `dvc push`, commit and tag; [section 2](#2-data-versioning-with-dvc))
2. Species tags: `dvc pull species` if the chunks haven't changed; otherwise `--chunk`, `--extract-species` and `--resolve-species`, then version `species/` the same way
3. `python cli.py --pipeline`: chunk, embed and load into ChromaDB (with the species tags)
4. `python cli.py --chat`: check the answers
5. `python cli.py --upload-species --publish-index`, then redeploy rag-service with the new index (root README, [Deploying to Cloud Run](../../README.md#deploying-to-cloud-run)). The published index carries the species lists it was tagged with, so the deployed rag-service uses those

The [refresh job](#3-scheduled-refresh-cloud-run-job) runs steps 1–3 and 5 (all but the human check) for every state on a schedule.

Each step can also be run on its own:

### Chunk Documents

***Step 1 of 5**: split each document into small, overlapping pieces of text.*

```bash
python cli.py --chunk
```

This will:

- Read each text file in `docs/title50` and `docs/regional_regulations`
- Clean each document (`chunking.py`): drop table-of-contents lines (`.....` leaders), `<br>` tags and bold/italic markers
- Split it by Markdown heading into sections, then split each section:
  - text into chunks of about 1,600 characters (~400 tokens) with 200 characters of overlap
  - tables into groups of up to 20 rows, **repeating the header row** in every chunk so each one stays readable
- Merge chunks under 200 characters into a neighbour, fold sections that are too short into the previous one (so no chunk is just a heading), and drop chunks with almost no words
- Start every chunk with `State – Title` and a `Section:` line with the last two heading levels, e.g.
  ```
  Federal – 50 CFR PART 622—FISHERIES OF THE CARIBBEAN, GULF OF AMERICA, AND SOUTH ATLANTIC
  Section: § 622.37 Size limits.

  All size limits in this section are minimum size limits ...
  ```
  This puts the state and document into the embedding, and into the text the LLM sees
- Save the chunks, with `state`, `title`, `link` and `section` columns, as JSONL files in `outputs/`
- Leave chunk files that didn't change untouched, and delete chunk and embedding files of documents that no longer exist

Sizes and limits are in `rag_config.py` (see [Tuning the RAG](#tuning-the-rag)).

### Extract Species Names

*After chunking: list the fish species each chunk names. With `--resolve-species`, this gives the zero-shot classifier's class list (`src/zero-shot`) and the species tags `--load` puts on the chunks. Only needed when the chunks changed; otherwise `dvc pull species` restores the saved answers.*

```bash
python cli.py --extract-species --states Georgia Florida   # omit --states for every regional document
```

This will:

- Read the regional chunk files in `outputs/`. Title 50 is skipped for now, although only its fishery Parts are downloaded: its ~8,600 chunks get no species tags, so species-specific federal rules (e.g. Gulf red snapper in Part 622) only come up through the unfiltered half of the search. Extracting them is future work: much of it is commercial rules (quotas, permits, gear) that tags would then prefer, and new federal species would change the species list and the classifier's classes
- Send each document's chunks to Gemini (`GENERATIVE_MODEL`) in batches of 20, numbered, and get back every species or species group they name (`species_extract.py`):
  - the name as written (`Dolphin`, `black bass`), with the chunk it appears in
  - a scientific name only if the text prints one; Gemini is told never to add its own, because names are resolved to species later, against ITIS
  - whether the name is a group, and the members the text lists for it. Table rows like "Pickerel | Chain, Grass and/or Redfin" give the group with its members' full names ("Chain Pickerel"); when combining, each member also counts as a mention with the group's context, since Gemini doesn't reliably list them on their own
  - the context: `regulated` (a limit, season, gear rule or release requirement for it in that state), `invasive` (named as a banned or invasive species, as Alaska does with largemouth bass) or `other` (definitions, bait lists, records)
- Retry a batch whose answer is cut off or malformed as two smaller batches
- Save each document's answers to `species/mentions/mentions-<doc>.json`, with a **fingerprint of the chunk texts** they were made from, and skip documents whose chunks and prompt haven't changed since (compared by fingerprint, not file dates, so it works after `dvc pull` or a copy from another machine). Answers saved before fingerprints existed get one recorded, without Gemini calls, if they're newer than their chunk file; otherwise they're redone
- Combine every document extracted so far into `species/species_mentions.csv`, one row per name (lowercased, asides in parentheses dropped, table order like "trout, brook" or "sole - dover" turned into "brook trout", footnote marks like "Sandbar+" and brackets dropped, plurals kept), most widespread first: the spellings seen, states (all, and those where it's regulated or named as invasive), counts, any scientific names given, group members and documents

Names aren't merged or resolved here: "dolphin" and "mahi mahi" stay separate rows. That's the next step.

### Resolve Species Names

*After extracting: turn the names into a list of species, the classifier's classes and the RAG's species tags.*

```bash
python cli.py --resolve-species
```

This will (`species_resolve.py`):

- Take the names some state regulates or bans as invasive (names only in record tables, definitions and the like are left out)
- Resolve each (state, name) with the first of:
  1. `regs_data_input/species_aliases.csv` for that state, then for every state (empty `state`)
  2. a scientific name the regulations print, looked up in [ITIS](https://www.itis.gov/)
  3. an exact match among ITIS's English common names. ITIS's search also matches parts of names ("mahi" finds a lizard), so only exact matches count. A one-word name from a group is tried with the group's name first ("sandbar" in a list of sharks is the sandbar shark), and a plural with no match is tried in the singular ("blue crabs" -> "blue crab")
- Map ITIS's outdated names to the accepted one ("walleye" has four) and subspecies to their species
- Keep fish (including sharks and lampreys) and shellfish (decapods: crabs, shrimp, lobster, crayfish; molluscs: clams, scallops, mussels, snails, squid, octopus)
- Choose between same-named species on different continents by keeping the one ITIS records in the U.S. (the American spotted bass, not a European one). Group names don't get this: Alaska's "rockfish" are not Maryland's
- Write `species/species.csv`, one row per species regulated somewhere, or banned somewhere as an invasive fish: `class_key`, common and scientific name, ITIS TSN, `kind` (fish or shellfish), the states regulating it or banning it, every name the regulations use for it, the groups it belongs to (for the RAG's group rules, e.g. "black bass") and how it was resolved
- Write `species/species_names.csv`: the species each state's names resolved to (Alaska's "king" is king salmon), which `--load` uses to tag the chunks
- Write `species/species_review.csv`: the names that need a decision, in this order: several species share the name (with the candidates), no ITIS match, only a genus or family matches, invasive invertebrates (a zebra mussel is only kept if you add it as an alias), aliases suggested by the regulations ("SABLEFISH (BLACK COD)" suggests "black cod"), and last, names dropped as not fish or shellfish (deer, ducks: check them only if something looks wrong)
- Cache every ITIS answer in `outputs/species/itis_cache.json` (a cache, not versioned). A first run makes about 1,200 calls (a few minutes); later runs take seconds

**Reviewing.** Don't edit `species.csv`: every run rewrites it. Add rows to `regs_data_input/species_aliases.csv` instead and rerun:

```
state,name,scientific_name,note
,mahi mahi,Coryphaena hippurus,Common name for dolphinfish
Texas,redfish,Sciaenops ocellatus,Texas Parks & Wildlife: red drum
,virginia,none,Fragment of a table row, not a species
```

- An empty `state` applies the alias in every state; a state makes it apply there only, for names that mean different fish in different places.
- Names are compared ignoring case, hyphens, apostrophes, the Hawaiian ʻokina and macrons, so an alias can be written in plain letters: `opelu` also matches `‘ōpelu`, and `pakuikui` matches `pāku‘iku‘i`.
- `scientific_name` is usually a species, but can be any rank ITIS knows (a genus, or an order like `Teuthida` for Alaska's "squid", which its rules treat as one group), or `none` to drop the name for good. Only use a genus or higher when the regulations treat the whole group alike: Alaska's rockfish limits differ by species, so they need separate classes.
- An alias is a reviewed decision, so its species is kept even where it would otherwise be left out (an invasive mussel).
- Write where the answer came from in `note` (a state agency page, FishBase), so it can be checked later.

Repeat until the review list has nothing left that matters, then publish.

`species/` is a normal folder (not a bucket mount), so the CSVs are visible on your machine. To publish them:

```bash
python cli.py --upload-species    # copy species/*.csv to gs://rag-regulation-docs/species/, skipping unchanged files
```

rag-service downloads the bucket copy at startup. `--load` uses the local `species/`, and the zero-shot pipeline gets a versioned copy with `dvc get` (`src/zero-shot`'s README). Version every list you keep with DVC ([Create a new species version](#create-a-new-species-version)).

### Generate Embeddings

***Step 2 of 5**: turn every chunk into a vector so chunks can be compared by similarity.*

```bash
python cli.py --embed
```

This will:

- Read the chunk files from `outputs/`
- Embed each chunk with `gemini-embedding-001` through Vertex AI (`google-genai` client), 256 dimensions, `task_type="RETRIEVAL_DOCUMENT"`. Questions are embedded with `task_type="RETRIEVAL_QUERY"` (`--query`, `--chat`), so they land near the passages that answer them. The two must match, so changing either means re-embedding everything.
- Save the chunks with their embeddings as new JSONL files (`embeddings-*.jsonl`)
- Retry a batch with growing waits (5–80 s) on API errors (e.g. rate limits) and dropped connections
- Skip files that are already embedded, so a rerun after a crash picks up where it stopped. A file is redone when its chunks changed, or when it was embedded with a different model, dimension or task type (recorded in each file's `embedding_config` column).

Model, dimension and batching are in `rag_config.py`.

### Load Embeddings into Vector Database

***Step 3 of 5**: store the vectors and their metadata in ChromaDB. This is the persistent piece: do it once and reuse it.*

```bash
python cli.py --load
```

This will:

- Create the collection `chunks-collection` (cosine distance), clearing it if it exists
- Load the embeddings and their metadata (`doc`, `state`, `title`, `link`, `section`) into it
- Tag each regional chunk with the species it names, one key per species (`sp_largemouth_bass: true`; the keys are `species.csv`'s `class_key`, the classifier's classes). The tags come from `--extract-species`'s answers in `species/mentions/` (which chunk names which species) and `species/species_names.csv` from `--resolve-species`; `dvc pull species` gets both. Without them the chunks load untagged, with a warning. A document's answers are used only if their chunks fingerprint matches its current chunks (mentions point at chunks by position); otherwise it gets no tags until `--extract-species` is rerun for it
- Write the data to `docker-volumes/chromadb`, which is bind-mounted into the ChromaDB container at `/data`. The index survives restarting or rebuilding the container, so you don't have to re-run chunk → embed → load every time.

### Query the Vector Database

***Step 4 of 5**: retrieve the chunks most similar to a question. No LLM yet, so you can see exactly what the model will be given.*

```bash
python cli.py --query
```

This will:

- Ask for a question (press Enter for the default: "Do I need to release a largemouth bass that I caught from Lake Lanier in Georgia?")
- Search ChromaDB, **filtered by state**: if the question names a state (or territory), only chunks from that state and federal documents are searched (`Federal` for Title 50, plus the federal guides in `regional_regulations.csv`, e.g. `Federal - Atlantic`). If the question names no state, all documents are searched.
- **Prefer chunks about the species**, if the question names one from `species/species.csv` ("largemouth bass") or you give its `class_key` with `--species largemouth_bass`, as the classifier will: up to half the results are chunks tagged with it by `--load`, and the rest come from the same search without the tags, so rules that never name the species (licenses, gear, closed waters) still come through. States without tags (outside the `--extract-species` run) and federal documents just get the usual search.
- Print the 5 closest chunks (`QUERY_N_RESULTS`) with their state, title, section, link and distance

State detection matches full state names only (not abbreviations like "GA"), and doesn't know which state a lake or river is in, so "Lake Lanier" alone searches everything. A name like "Mississippi River", or a species like "Florida pompano", also counts as that state.

Species detection matches a species' common name and the regulations' other names for it of two words or more ("hybrid striped bass"). One-word names the regulations use ("king") only count in a question about a state that uses them, and group names ("bass", "trout") don't select a species.

### Chat with LLM

***Step 5 of 5**: the full RAG loop: retrieve relevant chunks, hand them to the LLM as context, and get an answer grounded in the documents.*

```bash
python cli.py --chat
```

This will:

- Ask for a question (same default as `--query`)
- Retrieve the 10 most relevant chunks (`CHAT_N_RESULTS`), with the same state and species filters as `--query`. With `--species`, the prompt also tells the LLM which fish the angler's photo shows
- Send the question and the chunks to `gemini-3.1-flash-lite` (temperature 0.2), each numbered and labeled with its state, title, section and link:
  ```
  [3] Federal – 50 CFR PART 622—FISHERIES OF THE CARIBBEAN, GULF OF AMERICA, AND SOUTH ATLANTIC | Section: § 622.37 Size limits.
  Link: https://www.ecfr.gov/current/title-50/section-622.37
  All size limits in this section are minimum size limits ...
  ```
- Ask the LLM (via `SYSTEM_INSTRUCTION` in `rag_config.py`) to answer as Poisson, a friendly fishing buddy: brief unless asked for more, plain words, the occasional pun (never in a rule), calling its sources "the knowledgebase"; to cite each fact once with the one or two entries that state it, like `[3]`; to keep states apart, say whether a rule is state or federal, keep a rule's conditions with it, never assume a species belongs to a group an entry doesn't name it in, and ignore entries that don't apply
- When the question names a state other than where the fish was caught ("what about Georgia?"), the prompt says outright that the answer is about that state
- The first answer after a photo (no question typed) gets a fixed, glanceable shape, `FIRST_ANSWER_FORMAT`: the fish's name and one friendly line, then **Keep it?**, **Size**, **Bag limit** and **Season**, each with its citation, about 60 words. A line the knowledgebase doesn't cover is left out (only in this first answer; questions get an explicit "not in my knowledgebase"), and **Keep it?** only says Yes or No when an entry states that directly for this species and place, not from a conditional rule such as a license requirement. With none of the four lines covered, it says so in one sentence
- If the question names a state with no documents (e.g. Oregon), tell the LLM so; it then says so instead of borrowing another state's rules
- Print the answer, followed by a **Sources** list: one per document it cited (chunks of the same document merged, their sections listed together), renumbered [1], [2], ... in the order the answer cites them; repeats side by side are dropped and runs of citations cut to `MAX_CITATIONS_PER_FACT` (2)

The retrieval and answer code is in `chat.py` (`retrieve()`, `answer()`), shared with the chat server below, so the command line and the app answer the same way.

Example runs are in `logs/`: `pipeline_run.log` (a full `--pipeline` run) and `retrieval_example1.log` / `retrieval_example2.log` (`--chat` sessions).

### Chat server (the app's /chat)

`rag_service.py` serves `answer()` over HTTP for the app. The root `docker-compose.yml` starts it as `rag-service` on port 8005 with `docker compose up` (the server-only image from `Dockerfile.rag-service` that Cloud Run also runs, with this folder mounted so edits reload), and `api-service`'s `/chat` forwards to it. It answers from the ChromaDB index built by `python cli.py --pipeline`, so build that first.

| Endpoint | Request | Response |
|---|---|---|
| `GET /health` | | `{"status": "ok", "chromadb": true, "chunks": 12528, "index": "index_..."}` (`index` in embedded mode); `chromadb: false` while ChromaDB is down or empty |
| `POST /chat` | JSON `{"question", "species", "rag_keys", "location", "history"}` | `{"answer", "sources": [{"state", "title", "section", "link"}]}`; `400` with neither a question nor a species, `422` for a request bigger than a real chat (the `MAX_*` limits in `rag_config.py`, the same as api-service's), `503` if ChromaDB is unreachable, `502` if Gemini fails |

What it does with each field:
- **`question`**: the angler's question; `null` for the first answer after a photo, which asks whether the identified fish can be kept and its size limits, bag limits and seasons, answered in the short `FIRST_ANSWER_FORMAT`
- **`rag_keys`** (the classifier's keys from `/predict`, e.g. `["dolphin"]`): up to `SPECIES_FRACTION` of the chunks are ones tagged with that species, and the LLM is told which fish the photo shows. Without keys, a `species` name is matched like a name in a question
- **`location`** (location-service's `jurisdiction`, `kind`, `nearest_state`, `catch_date`): a state searches that state's and the federal documents; federal waters search the federal documents and the state the angler lands in; outside US waters returns a fixed answer without calling Gemini. A state named in the question wins over the location ("what about Georgia?"). The catch date goes into the prompt, for seasons
- **`history`**: the last `HISTORY_TURNS` messages go into the prompt, so follow-ups ("and the size limit?") make sense

Only the sources the answer cites are returned, renumbered to match the answer. Species lists: at startup it downloads `species.csv` and `species_names.csv` from `gs://rag-regulation-docs/species/` unless `species/` already has them; questions read them from memory, not from the bucket.

#### Embedded index (Cloud Run, Kubernetes)

Cloud Run keeps no disk between restarts, so a ChromaDB server can't hold the index there. Instead `rag-service` can open the index **in-process** from a local folder: set `CHROMADB_PATH`, and at startup it downloads the published index from the bucket into that folder. The index is read-only to the app (it only changes when the pipeline runs again), so every instance can hold its own copy and scale freely.

1. **Publish** the index after `--pipeline` (inside the llm-rag container):
   ```bash
   python cli.py --publish-index
   ```
   This builds the index from `outputs/embeddings-*.jsonl` with the same chromadb library `rag-service` reads it with (about 2.5 minutes), copies it to `outputs/index/`, and uploads it:
   ```
   gs://rag-regulation-docs/chromadb/index_<timestamp>/index.tar.gz   the index (~150 MB unpacked)
   gs://rag-regulation-docs/chromadb/index_<timestamp>/index.json     chromadb version, embedding settings, chunks (in total and per state), species-tagged chunks, docs.dvc and species.dvc hashes
   gs://rag-regulation-docs/chromadb/LATEST                           the newest index's name
   ```
   Without `GCS_BUCKET_NAME` it only builds `outputs/index/`. Run `dvc pull species` first (or `--extract-species`), so `species/mentions/` has answers matching the current chunks, or the index has no species tags (it warns). The archive also holds `species/species.csv` and `species_names.csv`, the lists the tags were made with; rag-service uses them, so an index and its species lists are always deployed together (indexes published before this fall back to `gs://rag-regulation-docs/species/`).
2. **Serve** it: run `rag-service` with `CHROMADB_PATH` (e.g. `/tmp/chromadb`) and `RAG_INDEX` (`latest`, or a pinned `index_<timestamp>` for anything users see). It logs the index it loaded, `/health` reports it, and it **refuses to start** if the index was built with another chromadb version or other embedding settings, instead of failing on the first question.

Uses about 350 MB of memory plus the index. Without `CHROMADB_PATH` it uses the ChromaDB server (`docker compose up`). On Cloud Run, `deploy.sh` sets these and pins `RAG_INDEX`; the image is `Dockerfile.rag-service` (only the server, without the pipeline image's gcsfuse mount and build tools).

To try embedded mode locally with `outputs/index/` (no bucket, no ChromaDB server), from the repo root, with the `rag-service` image `docker compose` builds:

```bash
docker run --rm -p 8005:8005 -v "$(pwd)/src/llm-rag:/app" -v "$(pwd)/../secrets:/secrets:ro" -e GOOGLE_APPLICATION_CREDENTIALS=/secrets/llm-service-account.json -e GCP_PROJECT=ac215-poisson -e CHROMADB_PATH=/app/outputs/index rag-service
```

Try it (with either running):

```bash
curl -s localhost:8005/chat -H 'Content-Type: application/json' -d '{"question": null, "species": "dolphin", "rag_keys": ["dolphin"], "location": {"jurisdiction": "Federal - Gulf", "kind": "federal", "nearest_state": "Florida", "catch_date": "2026-11-08"}}'
```

## 2. Data Versioning with DVC

`gs://rag-regulation-docs/docs/` always holds the latest download. DVC saves versions of it in `gs://rag-regulation-docs/dvc_store/`, and each version gets a Git tag, so you can get back the exact documents a given ChromaDB index was built from. Current version: `rag_docs_v4` (1,395 files).

### Set up

These commands were run once inside the container and their output is committed in `.dvc/`. Do not run them again.

```bash
dvc init --subdir                                                # DVC config lives in src/llm-rag/, not the repo root
dvc remote add -d rag-docs gs://rag-regulation-docs/dvc_store    # where DVC pushes document versions
dvc config cache.type copy                                       # docs/ is a gcsfuse mount, so the cache can't hard-link to it
```

### Create a new documents version

After `python cli.py --download` (or any change to the documents), inside the container:

```bash
dvc add docs     # hash every document and write docs.dvc
dvc push         # upload new/changed documents to gs://rag-regulation-docs/dvc_store
```

Outside the container, from the repo root (use the next version number):

```bash
git add src/llm-rag/docs.dvc src/llm-rag/.gitignore
git commit -m "Track RAG documents v5 with DVC"
git tag -a rag_docs_v5 -m "RAG documents v5: <what changed>"
git push --atomic origin main rag_docs_v5
```

Only changed files are uploaded; DVC skips files `dvc_store` already has.

### Retrieve a documents version

```bash
git checkout rag_docs_v3.0  # outside the container
dvc pull                    # inside the container: restores docs/ to that version
git checkout main           # outside, when done
```

> **`dvc pull` writes into `docs/`, which is the bucket.** Retrieving an old version overwrites the latest documents in `gs://rag-regulation-docs/docs/`. To copy an old version somewhere else instead, use `dvc get . docs --rev rag_docs_v2 -o /tmp/docs_v2`.

Tags made before the move into `src/` (`rag_docs_v2`) have `docs.dvc` at `llm-rag/docs.dvc`; later tags use `src/llm-rag/docs.dvc`.

### Create a new species version

The species data in `species/` is versioned the same way, in the same `dvc_store`, with its own tags: the per-document answers in `mentions/` (which chunk names which species, needed by `--load` for species tags), `species_mentions.csv` from `--extract-species`, and the reviewed `species.csv`, `species_names.csv` and `species_review.csv` from `--resolve-species`. After `--extract-species` (or a new reviewed `species.csv`), inside the container:

```bash
python cli.py --upload-species   # latest copy in gs://rag-regulation-docs/species/
dvc add species                  # hash the folder and write species.dvc
dvc push                         # upload the new version to gs://rag-regulation-docs/dvc_store
```

Outside the container, from the repo root (use the next version number, and name the documents version it was extracted from):

```bash
git add src/llm-rag/species.dvc src/llm-rag/.gitignore
git commit -m "Track species list v1.3 with DVC"
git tag -a species_v1.3 -m "Species list v1.3: <what changed>, from rag_docs_v4"
git push --atomic origin main species_v1.3
```

Current version: `species_v1.2`. To get an old version without touching the current one: `dvc get . species --rev species_v1.1 -o /tmp/species_v1.1`. A new species list changes the classifier's classes: rebuild them in `src/zero-shot` (`--classes`) and publish a release and an index together, so their keys match.

## 3. Scheduled refresh (Cloud Run Job)

`refresh.py` runs the whole flow above, from finding documents to a published index, without a person, and stops before anything reaches users. On Cloud Run it's the `rag-refresh` job (`./deploy.sh rag-refresh`), started monthly by Cloud Scheduler (`./deploy.sh rag-refresh-schedule`). Its entry point, `refresh_job.sh`, clones the repo and runs `refresh.py` from the clone, so changes are made, versioned and committed against the current `main`, not the copy in the image.

| Step | What happens | Where it ends up |
|---|---|---|
| 1. inputs | `dvc pull docs species` (the documents and species data of `main`); the chunks, embeddings and ITIS cache earlier runs left | from `dvc_store/` and `gs://rag-regulation-docs/refresh/outputs/` |
| 2. discover | the agent searches every state in `state_agencies.csv` (30 turns each) and the review writes `candidates.csv` | traces: `refresh/runs/<timestamp>/discover/` |
| 3. apply | **only** the pre-approved changes: valid documents with judge confidence ≥ 0.8. Removals (`missing`, `dead`), editions matched only by title and documents from review-only sources are never applied; they wait in `candidates.csv` for a person | `regional_regulations.csv` |
| 4. download | Title 50 and every listed regional document (unchanged ones are skipped by ETag) | `docs/` |
| 5. species | re-chunk; extract species only from documents whose chunks changed (by fingerprint); resolve them with ITIS and `species_aliases.csv` | `species/` |
| 6. version | `dvc add docs species` | `docs.dvc`, `species.dvc` |
| 7. index | embed only changed chunks, build the index, run the **gate**; if it passes: `dvc push`, update `gs://…/docs/`, publish | `chromadb/index_<timestamp>/` (with its species lists) |
| 8. PR | commit `regional_regulations.csv`, `candidates.csv`, `docs.dvc`, `species.dvc` and the report `logs/refresh/<timestamp>.md` on `data-refresh/<timestamp>`; open a pull request | GitHub |

**The gate** (`check_index` in `refresh.py`) compares the new index with the published one (`chromadb/LATEST`). A bad scrape usually shows up as lost text, so the gate refuses an index that:
- is empty;
- has less than 90% of the published index's chunks (`MIN_CHUNK_RATIO`);
- has no chunks for a state that had some;
- lost its species tags.

When the gate fails, nothing is published, pushed to the DVC remote or committed. The run exits with an error and writes its report to `refresh/runs/<timestamp>/report.md`. If the documents and species data are unchanged since the published index, no new index is published.

**Promoting a refresh** (the PR body lists the exact commands):
1. Review the PR: the documents added or replaced, the per-state chunk changes, and the candidates and species names waiting for a decision.
2. Merge it, then tag the merge commit with the proposed versions (`rag_docs_v5`, `species_v2`, ...).
3. Set `RAG_INDEX` in `deploy.sh` to the new index and run `./deploy.sh rag-service`. The index carries its species lists.

The candidates the job left in `candidates.csv` (removals, low-confidence documents) are approved by hand as before: set `approve` to `yes`, run `python cli.py --apply`, and the next run picks them up.

**One-time setup** (from the repo root, with `gcloud` logged in):

1. Create a fine-grained GitHub token for this repository only, with Contents and Pull requests set to read and write.
2. Store it in Secret Manager yourself; it never goes in the repo or a chat:
   ```bash
   read -rs TOKEN && printf %s "$TOKEN" | gcloud secrets create rag-refresh-github-token --data-file=- --project ac215-poisson
   ```
3. Create the job's service account and roles, then deploy the job and its schedule:
   ```bash
   ./deploy.sh setup                  # adds the rag-refresh service account: Vertex AI, read/write on the RAG bucket
   ./deploy.sh rag-refresh            # builds the pipeline image and deploys the job; grants it the secret
   ./deploy.sh rag-refresh-schedule   # Cloud Scheduler: REFRESH_SCHEDULE (default "0 6 1 * *", America/New_York)
   ```

**Running it by hand:**

```bash
gcloud run jobs execute rag-refresh --region us-central1 --project ac215-poisson   # a full run
gcloud run jobs execute rag-refresh --region us-central1 --project ac215-poisson \
    --update-env-vars "^@^REFRESH_STATES=Georgia,Ohio" --args refresh_job.sh,--dry-run  # a test: writes nothing
```

`refresh.py` options: `--states` (or `REFRESH_STATES`, comma-separated), `--max-steps` (or `REFRESH_MAX_STEPS`), `--skip-discover` (re-download the listed documents and rebuild only), `--no-pr` (publish without a pull request) and `--dry-run` (build and check the index; write nothing to the bucket, the DVC remote or GitHub). Locally, run the job's entry point in the pipeline container; it clones your checkout's committed `main` (uncommitted changes aren't in the clone):

```bash
docker compose run --rm --no-deps --entrypoint bash -e REFRESH_REPO_URL=/poisson -e REFRESH_BRANCH=main \
    -e GITHUB_REPO=Poisson-FishApp/AC215_Poisson llm-rag-cli refresh_job.sh --dry-run --states Georgia
```

**Cost per full run** (estimates): about 60 agent searches and reviews on `gemini-3.1-flash-lite`, with Google Search grounding; species extraction for new or changed documents; and embeddings for changed chunks only. Together these are a few dollars to about $20, mostly the searches. The job itself (2 vCPU for a few hours) costs well under $1. Regulations change about once a year, so monthly is plenty; to pause it, run `gcloud scheduler jobs pause rag-refresh-schedule --location us-central1 --project ac215-poisson`.

**Limits:**
- Coverage is limited by what agencies publish in a form the tools can read. Sites that block automated clients are reported, not worked around.
- New states bring new species names. Some resolve on their own through ITIS; the rest wait in `species_review.csv` (counted in the report).
- The classifier's classes only change when a zero-shot release is rebuilt from a new species version (`src/zero-shot`).

## 4. Tests

`tests/unit/` covers:
- the discovery agent, its tools and seed file, the review and apply steps, and change detection in the regional download;
- the chat (`test_chat.py`): state and species filtering, location handling, citation renumbering, merging a document's chunks into one source and capping citation runs, the first answer's format;
- species tags (`test_species_tags.py`): chunk fingerprints, and skipping mentions whose chunks changed;
- the refresh job (`test_refresh.py`): the gate, the bucket sync, the report, the GitHub calls, and whole runs with stand-ins for the pipeline, bucket, DVC, Git and GitHub (a published run with its PR, a failed gate, a dry run, a crash).

`tests/integration/` covers:
- `rag_service.py` over HTTP (`test_rag_service.py`): `/chat` and `/health` with a fake index and Gemini, and the size limits;
- the embedded index (`test_rag_index.py`): publish and fetch with a stand-in bucket, a real in-process ChromaDB, refusing mismatched versions and unsafe archives, the species lists packed with the index and used by rag-service;
- the live agency websites (`test_discover_tools_live.py`, opt-in).

Gemini, ChromaDB and the websites are faked (`tests/conftest.py`, `tests/chat_fakes.py`), so the tests need no credentials. From this folder with uv, inside the container, or from the repo root with `docker compose run --rm --no-deps llm-rag-cli python -m pytest -q`:

```bash
uv run pytest -q                          # offline tests; HTTP is faked, takes a few seconds
uv run pytest tests/unit -v               # one level
uv run pytest --cov --cov-report=term     # with coverage (what's measured: [tool.coverage.run] in pyproject.toml)
RUN_NETWORK_TESTS=1 uv run pytest -q -rs  # also check every entry_url in state_agencies.csv against the live sites (~1 min)
```

As CI does: `docker build -f Dockerfile.rag-service --target test -t poisson-rag-service:test . && docker run --rm poisson-rag-service:test`. More in [docs/testing.md](../../docs/testing.md).

The live tests skip sites that block automated clients (403 or a bot-protection page) and fail on anything else, such as an entry URL that now returns 404. A failure can also be a site that is temporarily down.

---

Adapted from https://github.com/dlops-io/llm-rag
