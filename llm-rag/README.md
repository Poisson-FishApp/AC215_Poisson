# RAG Pipeline for answering questions about recreational fishing regulations in the US

## 0. Input Data

The input data comes from federal Title 50 documents and various regional websites. The documents live in the GCS bucket at `gs://rag-regulation-docs/docs/`, and DVC versions them (see [Data Versioning with DVC](#2-data-versioning-with-dvc)). They are not stored in git.

```
gs://rag-regulation-docs/
├── docs/                       # latest documents, mounted at llm-rag/docs/ in the container
│   ├── title50/                # section-*.txt + title50metadata.csv
│   └── regional_regulations/   # one .txt per regional document + manifest.csv
└── dvc_store/                  # DVC remote: every committed version of docs/
```

Download both sets of documents straight into the bucket from inside the container:

```bash
python cli.py --download
```

### a) Title 50 Documents

`regs_data_input/title50download.py` downloads every section of eCFR Title 50 with the eCFR API into `docs/title50/`, one `section-<number>.txt` per section. It also writes `title50metadata.csv` (file name, section number and heading of each section), and deletes sections that are no longer in the current eCFR.

### b) Regional Regulations Documents

`regs_data_input/regional_regs_download.py` scrapes the text from the pdfs or htmls linked in the "link" column of `regs_data_input/regional_regulations.csv` into `docs/regional_regulations/`. To add or remove a document, edit that CSV and run `--download` again.

- `manifest.csv` records the state, title, URL, file name and download status of every row. `cli.py --load` uses it to tag each chunk with its state, title and link.
- If a URL fails, the previous copy of that document (if any) is kept.
- Characters that are not allowed in file names (`/`, `:`, ...) are replaced with `-`.

These documents are not comprehensive and quality varies - many of the documents include tables and other irregular formatting that is difficult to parse and not well-suited for chunking later...

## 1. RAG Container

**Check the location of the secrets folder for docker-compose.yml and the project ID `GCP_PROJECT` in `docker-shell.sh`.**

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

On startup the container mounts `gs://rag-regulation-docs/docs/` at `llm-rag/docs/` with `gcsfuse`, so everything the scripts read from or write to `docs/` is in the bucket. A few notes:

- **`privileged: true`** in `docker-compose.yml` is required for `gcsfuse` (FUSE) to work inside the container.
- **The whole repo is mounted** at `/poisson` (`..:/poisson`), and the container works in `/poisson/llm-rag`, so DVC can find `.git`. Code changes on your machine show up in the container immediately.
- **The mount only exists inside the container.** On your machine `llm-rag/docs/` stays empty.

The full flow, from new documents to a working chatbot:

1. `python cli.py --download`: download the documents into the bucket
2. `dvc add docs && dvc push`, then commit and tag: save a version of the documents (see [section 2](#2-data-versioning-with-dvc))
3. `python cli.py --pipeline`: chunk, embed and load into ChromaDB
4. `python cli.py --chat`: ask questions

Then, each step can be run individually with the steps below:

---



## Chunk Documents

***Step 1 of 5** — split each book into small, overlapping pieces of text. Smaller chunks retrieve more precisely, and the overlap keeps ideas from being cut in half at a boundary.*

```bash
python cli.py --chunk
```

This will:

- Read each text file in `docs/title50` and `docs/regional_regulations` (the GCS bucket mount)
- Split the text into chunks using the **recursive splitting**
- Save the chunks as JSONL files in the `outputs` directory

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
- Use the `gemini-embedding-001` model to generate the embeddings

---



## Load Embeddings into Vector Database

***Step 3 of 5** — store the vectors and their metadata in ChromaDB so they can be searched. This is the one persistent piece: do it once and reuse it.*

Load the generated embeddings into ChromaDB:

```bash
python cli.py --load
```

This will:

- Create a new collection (or clears an existing one)
- Load the embeddings and associated metadata into the collection
- Write the data to `docker-volumes/chromadb`, which is bind-mounted into the ChromaDB container at `/data` (see `docker-compose.yml`). This makes the vector database **persistent** — it survives restarting or rebuilding the container, so you don't have to re-run the chunk → embed → load steps every time.


---



## Query the Vector Database

***Step 4 of 5** — retrieve the chunks most similar to a question. No LLM yet: this is the retrieval half of RAG, so you can see exactly what the model will be given.*

Test querying the vector database:

```bash
python cli.py --query
```

This will:

- Generate an embedding for a sample query - either enter your own or press enter to use the default: "Do I need to release a largemouth bass that I caught from Lake Lanier in Georgia?"
- Perform similarity searches in the vector database
- Print the 5 closest chunks with their metadata (no filters are applied yet)

---



## Chat with LLM

***Step 5 of 5** — the full RAG loop: retrieve relevant chunks, hand them to the LLM as context, and get an answer grounded in your documents.*

Chat with the LLM using the RAG system:

```bash
python cli.py --chat
```

This will:

Takes a sample query - either enter your own or press enter to use the default: "Do I need to release a largemouth bass that I caught from Lake Lanier in Georgia?"

- Retrieves relevant context from the vector database
- Sends the query and context to the LLM
- Displays the LLM's response


---

## 2. Data Versioning with DVC

`gs://rag-regulation-docs/docs/` always holds the latest download. DVC saves versions of it in `gs://rag-regulation-docs/dvc_store/`, and each version gets a Git tag, so you can get back the exact documents a given ChromaDB index was built from.

### Set up

These commands were run once inside the container and their output is committed in `.dvc/`. Do not run them again.

```bash
dvc init --subdir                                                # DVC config lives in llm-rag/, not the repo root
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
git add llm-rag/docs.dvc llm-rag/.gitignore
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