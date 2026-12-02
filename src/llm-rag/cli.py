import argparse
import base64
import glob
import hashlib
import json
import os
import re
import shutil
import tempfile
import time

import chromadb
import httpx
import pandas as pd
import species_tags

# Retrieval and answers, shared with rag_service.py (the app's /chat)
from chat import (
    SPECIES_CSV,
    SPECIES_FOLDER,
    SPECIES_NAMES_CSV,
    answer,
    chunk_body,
    get_collection,
    llm_client,
    retrieve,
    source_label,
)
from chunking import chunk_document

# Vertex AI
from google.genai import errors, types

# Tunable settings (models, embedding, retrieval, prompt): edit them in rag_config.py
from rag_config import (
    CHROMADB_HOST,
    CHROMADB_PORT,
    COLLECTION_NAME,
    DISCOVERY_MODEL,
    DOCUMENT_TASK_TYPE,
    EMBEDDING_BATCH_SIZE,
    EMBEDDING_DIMENSION,
    EMBEDDING_MAX_RETRIES,
    EMBEDDING_MODEL,
    EMBEDDING_RETRY_DELAY,
    GENERATIVE_MODEL,
    QUERY_N_RESULTS,
    SPECIES_FRACTION,
)

# Setup
GCP_PROJECT = os.environ["GCP_PROJECT"]
# Saved with every embeddings file (and published index); embed() redoes a file whose embeddings were
# made with other settings
from rag_index import EMBEDDING_CONFIG  # noqa: E402

# GCS bucket folder, mounted here with gcsfuse by docker-entrypoint.sh and versioned with DVC
DOCS_FOLDER = "docs"
TITLE50_TITLE = "50 CFR (Title 50: Wildlife and Fisheries)"
OUTPUT_FOLDER = "outputs"
REGIONAL_CSV = os.path.join("regs_data_input", "regional_regulations.csv")
# Optional regional_regulations.csv columns, saved with every chunk (empty for Title 50)
EXTRA_METADATA_COLUMNS = ["doc_type", "water_type", "season"]
DISCOVER_TRACES_FOLDER = os.path.join(OUTPUT_FOLDER, "discover")
# --extract-species: Gemini's answers per document (which chunk names which species), versioned with
# the species lists (species.dvc) because --load builds each chunk's species tags from them
SPECIES_MENTIONS_FOLDER = os.path.join(SPECIES_FOLDER, "mentions")
# Species lists, versioned with DVC (species.dvc); --upload-species copies them to gs://<bucket>/species/
SPECIES_PREFIX = "species"
SPECIES_MENTIONS_CSV = os.path.join(SPECIES_FOLDER, "species_mentions.csv")
# --resolve-species: the class list, the names that need a decision, and the hand-checked aliases
SPECIES_REVIEW_CSV = os.path.join(SPECIES_FOLDER, "species_review.csv")
SPECIES_ALIASES_CSV = os.path.join("regs_data_input", "species_aliases.csv")
# --resolve-species: ITIS answers (a cache, not versioned)
ITIS_CACHE = os.path.join(OUTPUT_FOLDER, "species", "itis_cache.json")
DEFAULT_QUESTION = "Do I need to release a largemouth bass that I caught from Lake Lanier in Georgia?"


def load_doc_metadata():
    """Map each document name to its state, title, link and EXTRA_METADATA_COLUMNS.

    Regional documents use the download manifest; Title 50 sections use title50metadata.csv.
    """
    doc_metadata = {}

    manifest_path = os.path.join(DOCS_FOLDER, "regional_regulations", "manifest.csv")
    if os.path.exists(manifest_path):
        manifest = pd.read_csv(manifest_path, keep_default_na=False, dtype=str)
        # Older manifests leave "file" blank for failed downloads
        manifest = manifest[manifest["file"] != ""].drop_duplicates("file", keep="last")
        for _, row in manifest.iterrows():
            key = os.path.splitext(os.path.basename(row["file"].replace("\\", "/")))[0]
            doc_metadata[key] = {
                "state": row["state"],
                "title": row["title"],
                "link": row["url"],
                # Older manifests have no metadata columns
                **{column: row.get(column, "") for column in EXTRA_METADATA_COLUMNS},
            }
    else:
        print(f"No manifest at {manifest_path}; regional documents will have no state metadata")

    title50_path = os.path.join(DOCS_FOLDER, "title50", "title50metadata.csv")
    if os.path.exists(title50_path):
        sections = pd.read_csv(title50_path, keep_default_na=False, encoding="utf-8-sig", dtype=str)
        for _, row in sections.iterrows():
            # Older metadata files have no "part" column
            part = row.get("part", "")
            doc_metadata[os.path.splitext(row["filename"])[0]] = {
                "state": "Federal",
                "title": f"50 CFR {part}" if part else TITLE50_TITLE,
                "link": f"https://www.ecfr.gov/current/title-50/section-{row['number']}",
            }

    return doc_metadata


def default_doc_metadata(doc_name):
    """Metadata for a document missing from the manifest or Title 50 metadata."""
    if doc_name.startswith("section-"):
        return {"state": "Federal", "title": TITLE50_TITLE, "link": ""}
    return {"state": "", "title": doc_name, "link": ""}


def generate_text_embeddings(
    chunks,
    dimensionality: int = EMBEDDING_DIMENSION,
    batch_size=EMBEDDING_BATCH_SIZE,
    max_retries=EMBEDDING_MAX_RETRIES,
    retry_delay=EMBEDDING_RETRY_DELAY,
):
    # Max batch size is 250 for Vertex AI
    all_embeddings = []

    for i in range(0, len(chunks), batch_size):
        batch = chunks[i : i + batch_size]

        # Retry logic with exponential backoff
        retry_count = 0
        while retry_count <= max_retries:
            try:
                response = llm_client.models.embed_content(
                    model=EMBEDDING_MODEL,
                    contents=batch,
                    config=types.EmbedContentConfig(task_type=DOCUMENT_TASK_TYPE, output_dimensionality=dimensionality),
                )
                all_embeddings.extend([embedding.values for embedding in response.embeddings])
                break

            # APIError: the API returned an error (e.g. 429 rate limit).
            # TransportError: the connection failed or dropped before any response.
            except (errors.APIError, httpx.TransportError) as e:
                retry_count += 1
                if retry_count > max_retries:
                    print(f"Failed to generate embeddings after {max_retries} attempts. Last error: {str(e)}")
                    raise

                # Calculate delay with exponential backoff
                wait_time = retry_delay * (2 ** (retry_count - 1))
                print(
                    f"{type(e).__name__}: {e}. Retrying in {wait_time} seconds (attempt {retry_count}/{max_retries})..."
                )
                time.sleep(wait_time)

    return all_embeddings


def load_text_embeddings(df, collection, chunk_species=None, batch_size=500):

    # Species tags by chunk position, before the batches renumber the rows
    chunk_species = chunk_species or {}
    df["species"] = [chunk_species.get(i, []) for i in range(len(df))]

    # Generate ids
    df["id"] = df.index.astype(str)
    hashed_docs = df["doc"].apply(lambda x: hashlib.sha256(x.encode()).hexdigest()[:16])
    df["id"] = hashed_docs + "-" + df["id"]

    # Metadata is saved with each chunk by chunk(); ChromaDB only accepts str/int/float/bool values
    metadata_columns = ["doc", "state", "title", "link", "section"] + EXTRA_METADATA_COLUMNS
    for column in metadata_columns:
        if column not in df.columns:
            df[column] = ""
    df[metadata_columns] = df[metadata_columns].fillna("").astype(str)

    # Process data in batches
    total_inserted = 0
    for i in range(0, df.shape[0], batch_size):
        # Create a copy of the batch and reset the index
        batch = df.iloc[i : i + batch_size].copy().reset_index(drop=True)

        ids = batch["id"].tolist()
        documents = batch["chunk"].tolist()
        metadatas = [
            {**meta, **{species_tags.tag(key): True for key in keys}}
            for meta, keys in zip(batch[metadata_columns].to_dict("records"), batch["species"])
        ]
        embeddings = batch["embedding"].tolist()

        collection.add(ids=ids, documents=documents, metadatas=metadatas, embeddings=embeddings)
        total_inserted += len(batch)
        print(f"Inserted {total_inserted} items...")

    print(f"Finished inserting {total_inserted} items into collection '{collection.name}'")


def download():
    print("download()")
    # Imported here so the other commands don't need the scraping libraries loaded
    from regs_data_input import regional_regs_download, title50download

    if not os.path.ismount(DOCS_FOLDER):
        print(f"Warning: {DOCS_FOLDER}/ is not a GCS mount; documents will only be saved locally")

    title50download.download(os.path.join(DOCS_FOLDER, "title50"))
    regional_regs_download.download(os.path.join(DOCS_FOLDER, "regional_regulations"))


def discover(states=None, max_steps=None):
    """Let the agent look for each state's regulation documents and write candidates.csv for review.

    A state whose search fails (e.g. an API error after the retries) is reported and skipped, and its
    earlier rows in candidates.csv are kept. Returns (candidate rows, {failed state: error})."""
    print("discover()")
    # Imported here so the other commands don't need the scraping libraries loaded
    from regs_data_input import discover_agent, discover_review
    from regs_data_input.discover_tools import load_agencies

    agencies = load_agencies()
    states = states or list(agencies)
    unknown = [state for state in states if state not in agencies]
    if unknown:
        raise SystemExit(f"Not in state_agencies.csv: {', '.join(unknown)}. Options: {', '.join(agencies)}")
    max_steps = max_steps or discover_agent.MAX_STEPS

    os.makedirs(DISCOVER_TRACES_FOLDER, exist_ok=True)
    rows, reviewed, failed = [], [], {}
    for state in states:
        print(f"\n=== {state} ===")
        try:
            result = discover_agent.discover_state(state, llm_client, DISCOVERY_MODEL, agencies, max_steps=max_steps)
            print(f"{len(result['submissions'])} documents submitted in {result['steps']} turns: {result['summary']}")

            # Every tool call and result, for checking what the agent did
            trace_path = os.path.join(DISCOVER_TRACES_FOLDER, f"{re.sub(r'[^A-Za-z0-9]+', '_', state)}.json")
            with open(trace_path, "w", encoding="utf-8") as f:
                json.dump(result, f, indent=2, ensure_ascii=False, default=str)

            rows += discover_review.review_state(state, result["submissions"], llm_client, DISCOVERY_MODEL, agencies)
            reviewed.append(state)
        except Exception as e:
            failed[state] = f"{type(e).__name__}: {e}"
            print(f"{state} failed ({failed[state]}); its earlier rows in candidates.csv are kept")

    print()
    if reviewed:
        path = discover_review.write_candidates(rows, reviewed)
        discover_review.print_summary(rows)
        print(f'\nWrote {path}; set approve to "yes" on the changes to make, then run --apply')
    if failed:
        print(f"Failed: {', '.join(failed)}")
    return rows, failed


def extract_species(states=None):
    """List the species each regional chunk names and write species_mentions.csv for review."""
    print("extract_species()")
    import species_extract

    species_extract.extract(
        llm_client, GENERATIVE_MODEL, OUTPUT_FOLDER, SPECIES_MENTIONS_FOLDER, SPECIES_MENTIONS_CSV, states
    )


def resolve_species():
    """Resolve the extracted names to species with ITIS and the aliases; write species.csv and species_review.csv."""
    print("resolve_species()")
    import species_resolve

    if not os.path.exists(SPECIES_MENTIONS_CSV):
        raise SystemExit(f"No {SPECIES_MENTIONS_CSV}; run --extract-species first")
    os.makedirs(os.path.dirname(ITIS_CACHE), exist_ok=True)
    species_resolve.resolve(
        SPECIES_MENTIONS_CSV, SPECIES_ALIASES_CSV, ITIS_CACHE, SPECIES_CSV, SPECIES_NAMES_CSV, SPECIES_REVIEW_CSV
    )


def upload_species():
    """Copy species/*.csv to gs://$GCS_BUCKET_NAME/species/, the latest copy that --load and the classifier read."""
    print("upload_species()")
    bucket_name = os.environ.get("GCS_BUCKET_NAME")
    if not bucket_name:
        print("GCS_BUCKET_NAME not set, skipping upload")
        return
    from google.cloud import storage

    files = sorted(glob.glob(os.path.join(SPECIES_FOLDER, "*.csv")))
    if not files:
        raise SystemExit(f"No CSV files in {SPECIES_FOLDER}/; run --extract-species first")

    bucket = storage.Client(project=GCP_PROJECT).bucket(bucket_name)
    for path in files:
        blob_name = f"{SPECIES_PREFIX}/{os.path.basename(path)}"
        with open(path, "rb") as f:
            local_md5 = base64.b64encode(hashlib.md5(f.read()).digest()).decode()
        # Skip files the bucket already has with identical content
        remote = bucket.get_blob(blob_name)
        if remote and remote.md5_hash == local_md5:
            print(f"Unchanged, skipping: gs://{bucket_name}/{blob_name}")
            continue
        bucket.blob(blob_name).upload_from_filename(path)
        print(f"Uploaded {path} -> gs://{bucket_name}/{blob_name}")
    # Files only in the bucket (e.g. a reviewed species.csv not on this machine) are left alone;
    # past versions are kept by DVC in dvc_store/


def apply_candidates():
    print("apply_candidates()")
    from regs_data_input import discover_review

    discover_review.apply()


def chunk():
    print("chunk()")

    # Make dataset folders
    os.makedirs(OUTPUT_FOLDER, exist_ok=True)

    # Get the list of text file
    title50_files = glob.glob(os.path.join(DOCS_FOLDER, "title50", "*.txt"))
    regional_files = glob.glob(os.path.join(DOCS_FOLDER, "regional_regulations", "*.txt"))
    text_files = title50_files + regional_files
    print("Number of files to process:", len(text_files))

    doc_metadata = load_doc_metadata()

    # Process
    current_docs = set()
    total_chunks = 0
    for text_file in text_files:
        filename = os.path.basename(text_file)
        doc_name = os.path.splitext(filename)[0]  # Get the filename without extension
        meta = doc_metadata.get(doc_name) or default_doc_metadata(doc_name)

        with open(text_file, encoding="utf-8") as f:
            input_text = f.read()

        # Clean, split by section and table rows, and prefix each chunk with "State – Title"
        text_chunks = chunk_document(input_text, meta["state"], meta["title"])
        print(f"{filename}: {len(text_chunks)} chunks")
        if not text_chunks:
            continue
        current_docs.add(doc_name)
        total_chunks += len(text_chunks)

        # Save the chunks with their metadata
        data_df = pd.DataFrame(text_chunks, columns=["chunk", "section"])
        data_df["doc"] = doc_name
        data_df["state"] = meta["state"]
        data_df["title"] = meta["title"]
        data_df["link"] = meta["link"]
        for column in EXTRA_METADATA_COLUMNS:
            data_df[column] = meta.get(column, "")

        jsonl_filename = os.path.join(OUTPUT_FOLDER, f"chunks-{doc_name}.jsonl")
        new_content = data_df.to_json(orient="records", lines=True)
        # Leave unchanged files alone so embed() can skip them
        if os.path.exists(jsonl_filename):
            with open(jsonl_filename, encoding="utf-8") as json_file:
                if json_file.read() == new_content:
                    continue
        with open(jsonl_filename, "w", encoding="utf-8") as json_file:
            json_file.write(new_content)

    # Remove chunks and embeddings of documents that are gone (renamed, deleted or
    # now empty), so load() doesn't put them back into ChromaDB
    removed = 0
    for prefix in ("chunks-", "embeddings-"):
        for path in glob.glob(os.path.join(OUTPUT_FOLDER, f"{prefix}*.jsonl")):
            doc_name = os.path.basename(path)[len(prefix) : -len(".jsonl")]
            if doc_name not in current_docs:
                os.remove(path)
                removed += 1
    print(f"Created {total_chunks} chunks from {len(current_docs)} documents; removed {removed} outdated output files")


def embedded_with_current_config(jsonl_filename):
    """True if this embeddings file was made with the current model, dimension and task type."""
    with open(jsonl_filename, encoding="utf-8") as f:
        first = f.readline()
    return bool(first) and json.loads(first).get("embedding_config") == EMBEDDING_CONFIG


def embed():
    print("embed()")

    # Get the list of chunk files
    jsonl_files = glob.glob(os.path.join(OUTPUT_FOLDER, "chunks-*.jsonl"))
    print("Number of files to process:", len(jsonl_files))

    # Process
    for jsonl_file in jsonl_files:
        jsonl_filename = jsonl_file.replace("chunks-", "embeddings-")
        # Skip files already embedded since their chunks last changed, so a rerun
        # after a crash picks up where it stopped
        if (
            os.path.exists(jsonl_filename)
            and os.path.getmtime(jsonl_filename) >= os.path.getmtime(jsonl_file)
            and embedded_with_current_config(jsonl_filename)
        ):
            print("Already embedded, skipping:", jsonl_file)
            continue

        print("Processing file:", jsonl_file)

        data_df = pd.read_json(jsonl_file, lines=True)
        print("Shape:", data_df.shape)
        print(data_df.head())

        # Only the metadata changed (e.g. a new doc_type): keep the embeddings, update the rest
        if os.path.exists(jsonl_filename) and embedded_with_current_config(jsonl_filename):
            previous = pd.read_json(jsonl_filename, lines=True)
            if previous["chunk"].tolist() == data_df["chunk"].tolist():
                print("Chunk text unchanged, reusing embeddings")
                data_df["embedding"] = previous["embedding"]
                data_df["embedding_config"] = EMBEDDING_CONFIG
                with open(jsonl_filename, "w", encoding="utf-8") as json_file:
                    json_file.write(data_df.to_json(orient="records", lines=True))
                continue

        chunks = data_df["chunk"].values
        chunks = chunks.tolist()
        embeddings = generate_text_embeddings(chunks)
        data_df["embedding"] = embeddings
        data_df["embedding_config"] = EMBEDDING_CONFIG

        # Save
        print("Shape:", data_df.shape)
        print(data_df.head())

        with open(jsonl_filename, "w", encoding="utf-8") as json_file:
            json_file.write(data_df.to_json(orient="records", lines=True))


def load(client=None):
    """Load outputs/embeddings-*.jsonl into a fresh collection.

    Returns (chunks, species-tagged chunks, {state: chunks}).

    client: the ChromaDB server by default; --publish-index passes an embedded one."""
    print("load()")

    if client is None:
        # Clear Cache
        chromadb.api.client.SharedSystemClient.clear_system_cache()

        # Connect to chroma DB
        client = chromadb.HttpClient(host=CHROMADB_HOST, port=CHROMADB_PORT)

    collection_name = COLLECTION_NAME
    print("Creating collection:", collection_name)

    try:
        # Clear out any existing items in the collection
        client.delete_collection(name=collection_name)
        print(f"Deleted existing collection '{collection_name}'")
    except Exception:
        print(f"Collection '{collection_name}' did not exist. Creating new.")

    collection = client.create_collection(name=collection_name, metadata={"hnsw:space": "cosine"})
    print(f"Created new empty collection '{collection_name}'")
    print("Collection:", collection)

    # Get the list of embedding files
    jsonl_files = glob.glob(os.path.join(OUTPUT_FOLDER, "embeddings-*.jsonl"))
    print("Number of files to process:", len(jsonl_files))

    # Which species each chunk names, from --extract-species and --resolve-species
    chunk_species = species_tags.chunk_species(SPECIES_MENTIONS_FOLDER, SPECIES_NAMES_CSV, OUTPUT_FOLDER)

    # Process
    by_state = {}
    for jsonl_file in jsonl_files:
        print("Processing file:", jsonl_file)

        data_df = pd.read_json(jsonl_file, lines=True)
        print("Shape:", data_df.shape)
        print(data_df.head())
        for state, count in data_df["state"].fillna("").astype(str).value_counts().items():
            by_state[state] = by_state.get(state, 0) + int(count)

        # Load data
        doc_name = os.path.basename(jsonl_file)[len("embeddings-") : -len(".jsonl")]
        load_text_embeddings(data_df, collection, chunk_species.get(doc_name))

    tagged = sum(len(chunks) for chunks in chunk_species.values())
    print(f"Loaded {collection.count()} chunks ({tagged} tagged with species) into '{collection_name}'")
    return collection.count(), tagged, by_state


INDEX_FOLDER = os.path.join(OUTPUT_FOLDER, "index")


def build_index():
    """Build the index in-process from outputs/embeddings-*.jsonl into outputs/index/, with its index.json
    and the species lists it was tagged with. Returns its metadata (see rag_index.build_metadata).

    Built with the same chromadb library rag-service reads it with, so the versions always match."""
    print("build_index()")
    import rag_index
    from chat import embedded_client

    folder = INDEX_FOLDER
    # Build on the container's own disk: SQLite's many small synced writes are very slow on the
    # bind-mounted repo (Docker Desktop), then copy the finished index out in one go
    build_folder = tempfile.mkdtemp(prefix="rag-index-")
    chunks, tagged, by_state = load(embedded_client(build_folder))
    # Close the embedded database so everything is written to disk before it's copied and packed
    chromadb.api.client.SharedSystemClient.clear_system_cache()
    if os.path.exists(folder):
        shutil.rmtree(folder)
    shutil.copytree(build_folder, folder)
    shutil.rmtree(build_folder)

    # The species lists the tags came from go with the index, so deploying it brings matching lists
    bundled = rag_index.bundle_species(folder, [SPECIES_CSV, SPECIES_NAMES_CSV])
    metadata = rag_index.build_metadata(rag_index.new_name(), chunks, tagged, by_state)
    with open(os.path.join(folder, rag_index.METADATA), "w", encoding="utf-8") as f:
        json.dump(metadata, f, indent=2)
    print(
        f"Built {metadata['name']} in {folder}: {chunks} chunks, {tagged} tagged with species, "
        f"species lists: {', '.join(bundled) or 'none'}"
    )
    if not tagged:
        print(
            f"WARNING: no species tags (no --extract-species answers in {SPECIES_MENTIONS_FOLDER}/ that match "
            "the current chunks: `dvc pull species`, or run --extract-species); "
            "questions about a species won't prefer its chunks"
        )
    return metadata


def publish_index():
    """Build the index (build_index) and upload it to gs://$GCS_BUCKET_NAME/chromadb/, where rag-service's
    embedded mode (CHROMADB_PATH) downloads it. Without GCS_BUCKET_NAME it only builds outputs/index/
    (to try embedded mode locally)."""
    print("publish_index()")
    import rag_index

    metadata = build_index()
    bucket_name = os.environ.get("GCS_BUCKET_NAME")
    if not bucket_name:
        print("GCS_BUCKET_NAME not set, skipping upload")
        return metadata
    from google.cloud import storage

    bucket = storage.Client(project=GCP_PROJECT).bucket(bucket_name)
    print("Published", rag_index.publish(bucket, INDEX_FOLDER, metadata), "and pointed chromadb/LATEST at it")
    return metadata


def read_question():
    question = input("Ask a question about fishing regulations: ").strip()
    return question or DEFAULT_QUESTION


def print_search_scope(states, species, note):
    if states:
        print("States in question:", ", ".join(states), "(searching those and federal regulations)")
    else:
        print("No state named in the question; searching all documents")
    if species:
        print(
            "Species:",
            ", ".join(species.values()),
            f"(up to {SPECIES_FRACTION:.0%} of the results are chunks tagged with it)",
        )
    if note:
        print("Note:", note)


def given_species(class_keys):
    """--species as {class_key: common name}, or None to find the species in the question."""
    return species_tags.species_by_key(SPECIES_CSV, class_keys) if class_keys else None


def query(class_keys=None):
    print("query()")

    collection = get_collection()
    question = read_question()
    sources, states, species, note = retrieve(
        collection, question, n_results=QUERY_N_RESULTS, species=given_species(class_keys)
    )

    print("Question:", question)
    print_search_scope(states, species, note)
    print("Search results:")
    for number, source in enumerate(sources, 1):
        print(f"\n{source_label(number, source)}\nDistance: {source['distance']:.3f}")
        print(chunk_body(source)[:300])


def chat(class_keys=None):
    print("chat()")

    collection = get_collection()
    question = read_question()
    # Checks the --species keys exist (the app's rag_keys come from the classifier instead)
    given_species(class_keys)
    # The same answer() the app's /chat uses (rag_service.py); a species given with --species is
    # told to the LLM as the fish identified in the angler's photo
    result = answer(question, rag_keys=class_keys, collection=collection)

    print("Question:", question)
    print_search_scope(result["states"], result["species"], result["note"])
    print("Retrieved sources:")
    for number, source in enumerate(result["retrieved"], 1):
        print(source_label(number, source).split("\n")[0])

    print("\nLLM Response:", result["answer"])

    # The sources the answer cites, renumbered [1], [2], ... in the order the answer cites them
    if result["sources"]:
        print("\nSources:")
        for number, source in enumerate(result["sources"], 1):
            print(source_label(number, source))
    else:
        print("\n(The answer cites no sources.)")


def get():
    print("get()")

    collection = get_collection()

    # Get documents with filters
    results = collection.get(limit=10)
    print("\n\nResults:", results)


def pipeline():
    print("Starting RAG pipeline...")
    chunk()
    embed()
    load()
    print("RAG pipeline completed chunking, embedding, and loading.")


def main(args=None):
    print("CLI Arguments:", args)

    if args.discover:
        discover(args.states, args.max_steps)

    if args.apply:
        apply_candidates()

    if args.download:
        download()

    if args.chunk:
        chunk()

    if args.extract_species:
        extract_species(args.states)

    if args.resolve_species:
        resolve_species()

    if args.upload_species:
        upload_species()

    if args.embed:
        embed()

    if args.load:
        load()

    if args.publish_index:
        publish_index()

    if args.query:
        query(args.species)

    if args.chat:
        chat(args.species)

    if args.get:
        get()

    if args.pipeline:
        pipeline()
        return


if __name__ == "__main__":
    # Generate the inputs arguments parser
    # if you type into the terminal '--help', it will provide the description
    parser = argparse.ArgumentParser(description="CLI")

    parser.add_argument(
        "--discover",
        action="store_true",
        help="Let the agent find regulation documents and write regs_data_input/candidates.csv for review",
    )
    parser.add_argument(
        "--states",
        nargs="+",
        help='States for --discover or --extract-species, as named in state_agencies.csv (e.g. Georgia "New York"); default: all',
    )
    parser.add_argument(
        "--max-steps",
        type=int,
        help="For --discover: the agent's turns per state (default: MAX_STEPS in regs_data_input/discover_agent.py)",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Apply the approved rows of candidates.csv to regional_regulations.csv",
    )
    parser.add_argument(
        "--download",
        action="store_true",
        help="Download Title 50 and regional regulation documents into the GCS bucket (docs/)",
    )
    parser.add_argument(
        "--chunk",
        action="store_true",
        help="Chunk text",
    )
    parser.add_argument(
        "--extract-species",
        action="store_true",
        help="List the species named in the regional chunks (run --chunk first) and write species/species_mentions.csv",
    )
    parser.add_argument(
        "--resolve-species",
        action="store_true",
        help="Resolve species/species_mentions.csv to species with ITIS and regs_data_input/species_aliases.csv; write species.csv and species_review.csv",
    )
    parser.add_argument(
        "--upload-species",
        action="store_true",
        help="Copy species/*.csv to gs://<bucket>/species/ (version them with DVC: see the README)",
    )
    parser.add_argument(
        "--embed",
        action="store_true",
        help="Generate embeddings",
    )
    parser.add_argument(
        "--load",
        action="store_true",
        help="Load embeddings to vector db",
    )
    parser.add_argument(
        "--publish-index",
        action="store_true",
        help="Build the index from outputs/ in-process and upload it to gs://<bucket>/chromadb/ for "
        "rag-service's embedded mode (Cloud Run); run after --pipeline",
    )
    parser.add_argument(
        "--query",
        action="store_true",
        help="Query vector db",
    )
    parser.add_argument(
        "--chat",
        action="store_true",
        help="Chat with LLM",
    )
    parser.add_argument(
        "--species",
        nargs="+",
        help="For --query or --chat: the fish's class_key in species/species.csv (e.g. largemouth_bass), "
        "as the classifier will give it; default: the species named in the question",
    )
    parser.add_argument(
        "--get",
        action="store_true",
        help="Get documents from vector db",
    )
    parser.add_argument(
        "--pipeline",
        action="store_true",
        help="Run the entire pipeline: chunk, embed, and load",
    )
    args = parser.parse_args()

    main(args)
