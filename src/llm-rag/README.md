# RAG Pipeline for answering questions about recreational fishing regulations in the US

## 0. Input Data

The input data comes from federal Title 50 documents and various regional websites. The documents live in the GCS bucket at `gs://rag-regulation-docs/docs/`, and DVC versions them (see [Data Versioning with DVC](#2-data-versioning-with-dvc)). They are not stored in git.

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

The rest of Title 50 (endangered species lists, migratory birds, marine mammals, critical habitat, ...) is left out as off-topic. To change the selection, edit `TITLE50_CHAPTERS` / `TITLE50_PARTS` at the top of the script; every non-reserved Part in a listed chapter is included, so new Parts are picked up automatically. The script requests each Part separately (`?part=`), since the eCFR API ignores `?chapter=`. Each file is Markdown: the section heading as a `#` heading, one line per paragraph (`(a)`, `(b)`, ...), and tables as Markdown tables. It also writes `title50metadata.csv` (file name, section number, heading, and the Part the section belongs to, e.g. "PART 622—FISHERIES OF THE CARIBBEAN, GULF OF AMERICA, AND SOUTH ATLANTIC"), and deletes sections that are no longer in the current eCFR.

### b) Regional Regulations Documents

`regs_data_input/regional_regs_download.py` scrapes the text from the pdfs or htmls linked in the "link" column of `regs_data_input/regional_regulations.csv` into `docs/regional_regulations/`. To add or remove a document, edit that CSV and run `--download` again.

- Documents are saved as Markdown, so headings and tables survive for the chunker. PDFs go through `pymupdf4llm.to_markdown` with page headers and footers removed; web pages through `trafilatura` with Markdown output.
- `manifest.csv` records the state, title, URL, file name and download status of every row. `cli.py --chunk` uses it to label each chunk with its state, title and link.
- If a URL fails, the previous copy of that document (if any) is kept.
- Characters that are not allowed in file names (`/`, `:`, ...) are replaced with `-`.

These documents are not comprehensive and quality varies - many of the documents include tables and other irregular formatting that is difficult to parse and not well-suited for chunking later...

## 1. RAG Container

**The container is defined in the root `docker-compose.yml` (service `llm-rag-cli`), which sets the project ID, bucket and key file, and mounts the secrets folder next to the repo (`../secrets`). Override the project or bucket with `GCP_PROJECT` / `RAG_BUCKET_NAME` in your shell or a root `.env` file.**

The service account in `secrets/llm-service-account.json` needs Agent Platform User access and Storage Admin roles for Gemini calling and reading/writing to the `rag-regulation-docs` bucket.

Run the container with

```bash
sh docker-shell.sh --pipeline
```
to start the chunking, embedding, and loading pipeline.

If you do not want to automatically start the pipeline, just run

```bash
sh docker-shell.sh
```

On startup the container mounts `gs://rag-regulation-docs/docs/` at `src/llm-rag/docs/` with `gcsfuse`, so everything the scripts read from or write to `docs/` is in the bucket. A few notes:

- **`privileged: true`** in the root `docker-compose.yml` is required for `gcsfuse` (FUSE) to work inside the container.
- **The whole repo is mounted** at `/poisson` (`.:/poisson` in the root `docker-compose.yml`), and the container works in `/poisson/src/llm-rag`, so DVC can find `.git`. Code changes on your machine show up in the container immediately.
- **The mount only exists inside the container.** On your machine `src/llm-rag/docs/` stays empty.

The full flow, from new documents to a working chatbot:

1. `python cli.py --download`: download the documents into the bucket
2. `dvc add docs && dvc push`, then commit and tag: save a version of the documents (see [section 2](#2-data-versioning-with-dvc))
3. `python cli.py --pipeline`: chunk, embed and load into ChromaDB
4. `python cli.py --chat`: ask questions

Then, each step can be run individually with the steps below:

---



## Chunk Documents

***Step 1 of 5** — split each document into small, overlapping pieces of text. Smaller chunks retrieve more precisely, and the overlap keeps ideas from being cut in half at a boundary.*

```bash
python cli.py --chunk
```

This will:

- Read each text file in `docs/title50` and `docs/regional_regulations` (the GCS bucket mount)
- Clean each document (`chunking.py`): drop page numbers, table-of-contents lines (`.....` / `_____` leaders), "continued" headers, `<br>` tags and bold/italic markers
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
- Save the chunks, with `state`, `title`, `link` and `section` columns, as JSONL files in the `outputs` directory
- Leave chunk files that didn't change untouched, and delete chunk and embedding files of documents that no longer exist

Sizes and limits are constants at the top of `chunking.py`.

---


## Generate Embeddings

***Step 2 of 5** — turn every chunk into a numeric vector that captures its meaning, so chunks can be compared by similarity later.*

Generate embeddings for the text chunks:

```bash
python cli.py --embed
```

This will:

- Read the chunk files created in the previous section
- Use the **Gemini Enterprise Agent Platform** (formerly Vertex AI) text embeddings API to generate embeddings for each chunk
- Save the chunks with their embeddings as new JSONL files
- Use the `gemini-embedding-001` model to generate the embeddings, with `task_type="RETRIEVAL_DOCUMENT"`. Questions are embedded with `task_type="RETRIEVAL_QUERY"` (`--query`, `--chat`), so they land near the passages that answer them. The two must match, so changing either means re-embedding everything.
- Retry a batch with growing waits (5–80 s) on API errors (e.g. rate limits) and dropped connections
- Skip files that are already embedded, so a rerun after a crash picks up where it stopped. A file is redone when its chunks changed, or when it was embedded with a different model, dimension or task type (recorded in each file's `embedding_config` column).

---



## Load Embeddings into Vector Database

***Step 3 of 5** — store the vectors and their metadata in ChromaDB so they can be searched. This is the one persistent piece: do it once and reuse it.*

Load the generated embeddings into ChromaDB:

```bash
python cli.py --load
```

This will:

- Create a new collection (or clears an existing one)
- Load the embeddings and their metadata (`doc`, `state`, `title`, `link`, `section`) into the collection
- Write the data to `docker-volumes/chromadb`, which is bind-mounted into the ChromaDB container at `/data` (see the root `docker-compose.yml`). This makes the vector database **persistent** — it survives restarting or rebuilding the container, so you don't have to re-run the chunk → embed → load steps every time.


---



## Query the Vector Database

***Step 4 of 5** — retrieve the chunks most similar to a question. No LLM yet: this is the retrieval half of RAG, so you can see exactly what the model will be given.*

Test querying the vector database:

```bash
python cli.py --query
```

This will:

- Generate an embedding for a sample query - either enter your own or press enter to use the default: "Do I need to release a largemouth bass that I caught from Lake Lanier in Georgia?"
- Perform a similarity search in the vector database, **filtered by state**: if the question names a state (or territory), only chunks from that state and federal documents are searched (`Federal` for Title 50, plus the federal guides in `regional_regulations.csv`, e.g. `Federal - Atlantic`). If the question names no state, all documents are searched.
- Print the 5 closest chunks with their state, title, section, link and distance

State detection matches full state names only (not abbreviations like "GA"), and doesn't know which state a lake or river is in, so "Lake Lanier" alone searches everything. A name like "Mississippi River" also counts as the state Mississippi.

---



## Chat with LLM

***Step 5 of 5** — the full RAG loop: retrieve relevant chunks, hand them to the LLM as context, and get an answer grounded in your documents.*

Chat with the LLM using the RAG system:

```bash
python cli.py --chat
```

This will:

Takes a sample query - either enter your own or press enter to use the default: "Do I need to release a largemouth bass that I caught from Lake Lanier in Georgia?"

- Retrieves the 10 most relevant chunks from the vector database, with the same state filter as `--query`
- Sends the query and the chunks to the LLM, each numbered and labeled with its state, title, section and link:
  ```
  [3] Federal – 50 CFR PART 622—FISHERIES OF THE CARIBBEAN, GULF OF AMERICA, AND SOUTH ATLANTIC | Section: § 622.37 Size limits.
  Link: https://www.ecfr.gov/current/title-50/section-622.37
  All size limits in this section are minimum size limits ...
  ```
- Asks the LLM (via the system instruction) to cite every statement with excerpt numbers like `[3]`, keep states apart, say whether a rule is state or federal, and ignore excerpts that don't apply
- If the question names a state with no documents (e.g. Florida), tells the LLM so; it then says so instead of borrowing another state's rules
- Displays the LLM's response, followed by a **Sources** list with the title, section and link of each excerpt it cited


---

## 2. Data Versioning with DVC

`gs://rag-regulation-docs/docs/` always holds the latest download. DVC saves versions of it in `gs://rag-regulation-docs/dvc_store/`, and each version gets a Git tag, so you can get back the exact documents a given ChromaDB index was built from.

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

Outside the container, from the repo root:

```bash
git add src/llm-rag/docs.dvc src/llm-rag/.gitignore
git commit -m "Track RAG documents v1 with DVC"
git tag -a rag_docs_v1 -m "RAG documents v1: <what changed>"
git push --atomic origin main rag_docs_v1
```

Only changed files are uploaded; DVC skips files `dvc_store` already has.

### Retrieve a documents version

```bash
git checkout rag_docs_v1    # outside the container
dvc pull                    # inside the container: restores docs/ to that version
git checkout main           # outside, when done
```

> **`dvc pull` writes into `docs/`, which is the bucket.** Retrieving an old version overwrites the latest documents in `gs://rag-regulation-docs/docs/`. To copy an old version somewhere else instead, use `dvc get . docs --rev rag_docs_v1 -o /tmp/docs_v1`.

---

Adapted from https://github.com/dlops-io/llm-rag