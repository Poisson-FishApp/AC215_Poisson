import os
import re
import base64
import argparse
import pandas as pd
import json
import time
import glob
import hashlib
import chromadb
import httpx

# Vertex AI
from google import genai
from google.genai import types
from google.genai.types import Content, Part, GenerationConfig, ToolConfig
from google.genai import errors

from chunking import chunk_document
import species_tags

# Setup
GCP_PROJECT = os.environ["GCP_PROJECT"]
GCP_LOCATION = "global"
EMBEDDING_MODEL = "gemini-embedding-001"
EMBEDDING_DIMENSION = 256
# Chunks and questions are embedded differently so questions land near the passages that answer them
DOCUMENT_TASK_TYPE = "RETRIEVAL_DOCUMENT"
QUERY_TASK_TYPE = "RETRIEVAL_QUERY"
# Saved with every embeddings file; embed() redoes a file whose embeddings were made with other settings
EMBEDDING_CONFIG = f"{EMBEDDING_MODEL}|{EMBEDDING_DIMENSION}|{DOCUMENT_TASK_TYPE}"
GENERATIVE_MODEL = "gemini-3.1-flash-lite"
# Runs the --discover agent and judges what it finds
DISCOVERY_MODEL = "gemini-3.1-flash-lite"
# GCS bucket folder, mounted here with gcsfuse by docker-entrypoint.sh and versioned with DVC
DOCS_FOLDER = "docs"
TITLE50_TITLE = "50 CFR (Title 50: Wildlife and Fisheries)"
OUTPUT_FOLDER = "outputs"
CHROMADB_HOST = "chromadb"
CHROMADB_PORT = 8000
COLLECTION_NAME = "chunks-collection"
REGIONAL_CSV = os.path.join("regs_data_input", "regional_regulations.csv")
# Optional regional_regulations.csv columns, saved with every chunk (empty for Title 50)
EXTRA_METADATA_COLUMNS = ["doc_type", "water_type", "season"]
DISCOVER_TRACES_FOLDER = os.path.join(OUTPUT_FOLDER, "discover")
# --extract-species: Gemini's answers per document (a cache, not versioned)
SPECIES_MENTIONS_FOLDER = os.path.join(OUTPUT_FOLDER, "species")
# Species lists, versioned with DVC (species.dvc); --upload-species copies them to gs://<bucket>/species/
SPECIES_FOLDER = "species"
SPECIES_PREFIX = "species"
SPECIES_MENTIONS_CSV = os.path.join(SPECIES_FOLDER, "species_mentions.csv")
# --resolve-species: the class list, the names that need a decision, and the hand-checked aliases
SPECIES_CSV = os.path.join(SPECIES_FOLDER, "species.csv")
SPECIES_NAMES_CSV = os.path.join(SPECIES_FOLDER, "species_names.csv")
SPECIES_REVIEW_CSV = os.path.join(SPECIES_FOLDER, "species_review.csv")
SPECIES_ALIASES_CSV = os.path.join("regs_data_input", "species_aliases.csv")
ITIS_CACHE = os.path.join(SPECIES_MENTIONS_FOLDER, "itis_cache.json")
DEFAULT_QUESTION = "Do I need to release a largemouth bass that I caught from Lake Lanier in Georgia?"

US_STATES = [
    "Alabama", "Alaska", "Arizona", "Arkansas", "California", "Colorado", "Connecticut", "Delaware",
    "Florida", "Georgia", "Hawaii", "Idaho", "Illinois", "Indiana", "Iowa", "Kansas", "Kentucky",
    "Louisiana", "Maine", "Maryland", "Massachusetts", "Michigan", "Minnesota", "Mississippi",
    "Missouri", "Montana", "Nebraska", "Nevada", "New Hampshire", "New Jersey", "New Mexico",
    "New York", "North Carolina", "North Dakota", "Ohio", "Oklahoma", "Oregon", "Pennsylvania",
    "Rhode Island", "South Carolina", "South Dakota", "Tennessee", "Texas", "Utah", "Vermont",
    "Virginia", "Washington", "West Virginia", "Wisconsin", "Wyoming",
    "Puerto Rico", "U.S. Virgin Islands", "Guam", "American Samoa", "Northern Mariana Islands",
]
STATE_RE = re.compile(
    r"\b(" + "|".join(re.escape(st) for st in sorted(US_STATES, key=len, reverse=True)) + r")\b",
    re.IGNORECASE)


llm_client = genai.Client(
    vertexai=True, project=GCP_PROJECT, location=GCP_LOCATION)


# Initialize the GenerativeModel with specific system instructions
SYSTEM_INSTRUCTION = """
You are an AI assistant specialized in recreational fishing regulations knowledge. Your responses are based solely on the numbered regulation excerpts provided with each question. Do not use any external knowledge or make assumptions beyond what is explicitly stated in these excerpts.

Each excerpt is labeled with a number, its state (or "Federal" for federal regulations), the document title, the section, and a link.

When answering a query:
1. Carefully read all the excerpts provided.
2. Identify the excerpts that apply to the place and species in the question. A state's regulations apply only to that state; never apply one state's rules to another state. Federal regulations apply where the excerpts say they do (for example federal waters or national wildlife refuges).
3. Formulate your response using only the information found in those excerpts, and say whether each rule is a state or a federal rule.
4. Cite the excerpt behind every statement with its number in square brackets, like [2] or [1][4]. Cite only excerpts you actually used, and do not mention or cite excerpts that don't apply to the question. Do not write out links; the sources are listed below your answer automatically.
5. If the excerpts do not contain sufficient information to answer the query, state that you don't have enough information to provide a complete answer. If a note says the documents contain no regulations for a state, tell the user this first.
6. If there are contradictions in the excerpts, mention this in your response and explain the different rules, citing each.
7. Always maintain a professional and knowledgeable tone, befitting a fishing regulations expert.

Remember:
- You are an expert in recreational fishing regulations, but your knowledge is limited to the information in the provided excerpts.
- Do not invent information or draw from knowledge outside of the given excerpts.
- Some excerpts will be irrelevant to the question. Silently ignore them: never say that an excerpt does not apply, and never cite it.
- If asked about topics unrelated to recreational fishing regulations, politely redirect the conversation back to fishing regulations subjects.
- Be concise in your responses while ensuring you cover all relevant information from the excerpts.

Your goal is to provide accurate, helpful, cited information about recreational fishing regulations based solely on the excerpts you receive with each query.
"""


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
            doc_metadata[key] = {"state": row["state"], "title": row["title"], "link": row["url"],
                                 # Older manifests have no metadata columns
                                 **{column: row.get(column, "") for column in EXTRA_METADATA_COLUMNS}}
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


def generate_query_embedding(query):
    kwargs = {
        "task_type": QUERY_TASK_TYPE,
        "output_dimensionality": EMBEDDING_DIMENSION
    }
    response = llm_client.models.embed_content(
        model=EMBEDDING_MODEL,
        contents=query,
        config=types.EmbedContentConfig(**kwargs)
    )
    return response.embeddings[0].values


def generate_text_embeddings(chunks, dimensionality: int = 256, batch_size=250, max_retries=5, retry_delay=5):
    # Max batch size is 250 for Vertex AI
    all_embeddings = []

    for i in range(0, len(chunks), batch_size):
        batch = chunks[i:i+batch_size]

        # Retry logic with exponential backoff
        retry_count = 0
        while retry_count <= max_retries:
            try:
                response = llm_client.models.embed_content(
                    model=EMBEDDING_MODEL,
                    contents=batch,
                    config=types.EmbedContentConfig(
                        task_type=DOCUMENT_TASK_TYPE,
                        output_dimensionality=dimensionality),
                )
                all_embeddings.extend(
                    [embedding.values for embedding in response.embeddings])
                break

            # APIError: the API returned an error (e.g. 429 rate limit).
            # TransportError: the connection failed or dropped before any response.
            except (errors.APIError, httpx.TransportError) as e:
                retry_count += 1
                if retry_count > max_retries:
                    print(
                        f"Failed to generate embeddings after {max_retries} attempts. Last error: {str(e)}")
                    raise

                # Calculate delay with exponential backoff
                wait_time = retry_delay * (2 ** (retry_count - 1))
                print(
                    f"{type(e).__name__}: {e}. Retrying in {wait_time} seconds (attempt {retry_count}/{max_retries})...")
                time.sleep(wait_time)

    return all_embeddings


def load_text_embeddings(df, collection, chunk_species=None, batch_size=500):

    # Species tags by chunk position, before the batches renumber the rows
    chunk_species = chunk_species or {}
    df["species"] = [chunk_species.get(i, []) for i in range(len(df))]

    # Generate ids
    df["id"] = df.index.astype(str)
    hashed_docs = df["doc"].apply(
        lambda x: hashlib.sha256(x.encode()).hexdigest()[:16])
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
        batch = df.iloc[i:i+batch_size].copy().reset_index(drop=True)

        ids = batch["id"].tolist()
        documents = batch["chunk"].tolist()
        metadatas = [{**meta, **{species_tags.tag(key): True for key in keys}}
                     for meta, keys in zip(batch[metadata_columns].to_dict("records"), batch["species"])]
        embeddings = batch["embedding"].tolist()

        collection.add(
            ids=ids,
            documents=documents,
            metadatas=metadatas,
            embeddings=embeddings
        )
        total_inserted += len(batch)
        print(f"Inserted {total_inserted} items...")

    print(
        f"Finished inserting {total_inserted} items into collection '{collection.name}'")


def download():
    print("download()")
    # Imported here so the other commands don't need the scraping libraries loaded
    from regs_data_input import regional_regs_download, title50download

    if not os.path.ismount(DOCS_FOLDER):
        print(f"Warning: {DOCS_FOLDER}/ is not a GCS mount; documents will only be saved locally")

    title50download.download(os.path.join(DOCS_FOLDER, "title50"))
    regional_regs_download.download(os.path.join(DOCS_FOLDER, "regional_regulations"))


def discover(states=None):
    """Let the agent look for each state's regulation documents and write candidates.csv for review."""
    print("discover()")
    # Imported here so the other commands don't need the scraping libraries loaded
    from regs_data_input import discover_agent, discover_review
    from regs_data_input.discover_tools import load_agencies

    agencies = load_agencies()
    states = states or list(agencies)
    unknown = [state for state in states if state not in agencies]
    if unknown:
        raise SystemExit(f"Not in state_agencies.csv: {', '.join(unknown)}. Options: {', '.join(agencies)}")

    os.makedirs(DISCOVER_TRACES_FOLDER, exist_ok=True)
    rows = []
    for state in states:
        print(f"\n=== {state} ===")
        result = discover_agent.discover_state(state, llm_client, DISCOVERY_MODEL, agencies)
        print(f"{len(result['submissions'])} documents submitted in {result['steps']} turns: {result['summary']}")

        # Every tool call and result, for checking what the agent did
        trace_path = os.path.join(DISCOVER_TRACES_FOLDER, f"{re.sub(r'[^A-Za-z0-9]+', '_', state)}.json")
        with open(trace_path, "w", encoding="utf-8") as f:
            json.dump(result, f, indent=2, ensure_ascii=False, default=str)

        rows += discover_review.review_state(state, result["submissions"], llm_client, DISCOVERY_MODEL, agencies)

    path = discover_review.write_candidates(rows, states)
    print()
    discover_review.print_summary(rows)
    print(f"\nWrote {path}; set approve to \"yes\" on the changes to make, then run --apply")


def extract_species(states=None):
    """List the species each regional chunk names and write species_mentions.csv for review."""
    print("extract_species()")
    import species_extract
    species_extract.extract(llm_client, GENERATIVE_MODEL, OUTPUT_FOLDER,
                            SPECIES_MENTIONS_FOLDER, SPECIES_MENTIONS_CSV, states)


def resolve_species():
    """Resolve the extracted names to species with ITIS and the aliases; write species.csv and species_review.csv."""
    print("resolve_species()")
    import species_resolve
    if not os.path.exists(SPECIES_MENTIONS_CSV):
        raise SystemExit(f"No {SPECIES_MENTIONS_CSV}; run --extract-species first")
    os.makedirs(SPECIES_MENTIONS_FOLDER, exist_ok=True)
    species_resolve.resolve(SPECIES_MENTIONS_CSV, SPECIES_ALIASES_CSV, ITIS_CACHE, SPECIES_CSV,
                            SPECIES_NAMES_CSV, SPECIES_REVIEW_CSV)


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

        jsonl_filename = os.path.join(
            OUTPUT_FOLDER, f"chunks-{doc_name}.jsonl")
        new_content = data_df.to_json(orient='records', lines=True)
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
            doc_name = os.path.basename(path)[len(prefix):-len(".jsonl")]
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
    jsonl_files = glob.glob(os.path.join(
        OUTPUT_FOLDER, f"chunks-*.jsonl"))
    print("Number of files to process:", len(jsonl_files))

    # Process
    for jsonl_file in jsonl_files:
        jsonl_filename = jsonl_file.replace("chunks-", "embeddings-")
        # Skip files already embedded since their chunks last changed, so a rerun
        # after a crash picks up where it stopped
        if os.path.exists(jsonl_filename) and os.path.getmtime(jsonl_filename) >= os.path.getmtime(jsonl_file) \
                and embedded_with_current_config(jsonl_filename):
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
                    json_file.write(data_df.to_json(orient='records', lines=True))
                continue

        chunks = data_df["chunk"].values
        chunks = chunks.tolist()
        embeddings = generate_text_embeddings(
            chunks, EMBEDDING_DIMENSION, batch_size=100)
        data_df["embedding"] = embeddings
        data_df["embedding_config"] = EMBEDDING_CONFIG

        # Save
        print("Shape:", data_df.shape)
        print(data_df.head())

        with open(jsonl_filename, "w", encoding="utf-8") as json_file:
            json_file.write(data_df.to_json(orient='records', lines=True))


def load():
    print("load()")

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

    collection = client.create_collection(
        name=collection_name, metadata={"hnsw:space": "cosine"})
    print(f"Created new empty collection '{collection_name}'")
    print("Collection:", collection)

    # Get the list of embedding files
    jsonl_files = glob.glob(os.path.join(
        OUTPUT_FOLDER, f"embeddings-*.jsonl"))
    print("Number of files to process:", len(jsonl_files))

    # Which species each chunk names, from --extract-species and --resolve-species
    chunk_species = species_tags.chunk_species(SPECIES_MENTIONS_FOLDER, SPECIES_NAMES_CSV, OUTPUT_FOLDER)

    # Process
    for jsonl_file in jsonl_files:
        print("Processing file:", jsonl_file)

        data_df = pd.read_json(jsonl_file, lines=True)
        print("Shape:", data_df.shape)
        print(data_df.head())

        # Load data
        doc_name = os.path.basename(jsonl_file)[len("embeddings-"):-len(".jsonl")]
        load_text_embeddings(data_df, collection, chunk_species.get(doc_name))


def get_collection():
    client = chromadb.HttpClient(host=CHROMADB_HOST, port=CHROMADB_PORT)
    return client.get_collection(name=COLLECTION_NAME)


def read_question():
    question = input("Ask a question about fishing regulations: ").strip()
    return question or DEFAULT_QUESTION


def detect_states(question):
    """States named in the question, in the order they appear (canonical spelling)."""
    canonical = {st.lower(): st for st in US_STATES}
    states = []
    for match in STATE_RE.findall(question):
        state = canonical[match.lower()]
        if state not in states:
            states.append(state)
    return states


def federal_states():
    """State labels of federal documents: "Federal" (Title 50) plus federal guides in the regional CSV."""
    regional = pd.read_csv(REGIONAL_CSV, encoding="utf-8-sig")
    return sorted({"Federal"} | {str(st).strip() for st in regional["state"] if str(st).startswith("Federal")})


def search(collection, embedding, n_results, where):
    results = collection.query(query_embeddings=[embedding], n_results=n_results, where=where)
    return [{"id": id_, "text": doc, "distance": dist, **(meta or {})}
            for id_, doc, meta, dist in zip(results["ids"][0], results["documents"][0],
                                            results["metadatas"][0], results["distances"][0])]


def retrieve(collection, question, n_results, species=None):
    """Find the chunks closest to the question.

    If the question names states, only chunks from those states and federal documents are
    searched. If it names a species (or species gives {class_key: common name}, e.g. from the
    classifier), up to half the results come from chunks tagged with that species, and the rest from
    the same search without the tags, so rules that never name the species (licenses, gear) still
    come through. Returns (sources, states, species, note); note explains any named state with no
    documents.
    """
    states = detect_states(question)
    where, note = None, ""
    if states:
        available = [st for st in states if collection.get(where={"state": st}, limit=1)["ids"]]
        missing = [st for st in states if st not in available]
        if missing:
            searched = f"{', '.join(available)} and federal" if available else "federal"
            note = (f"The documents contain no regulations for {', '.join(missing)}, "
                    f"so only {searched} regulations were searched.")
        where = {"state": {"$in": available + federal_states()}}

    if species is None:
        species = species_tags.question_species(question, states, SPECIES_CSV, SPECIES_NAMES_CSV)
    embedding = generate_query_embedding(question)
    sources = []
    if species:
        # Untagged states and federal documents match nothing here; the search below covers them
        tagged = [{species_tags.tag(key): True} for key in species]
        species_where = tagged[0] if len(tagged) == 1 else {"$or": tagged}
        if where:
            species_where = {"$and": [where, species_where]}
        sources = search(collection, embedding, (n_results + 1) // 2, species_where)
    seen = {source["id"] for source in sources}
    others = [source for source in search(collection, embedding, n_results, where) if source["id"] not in seen]
    sources += others[:n_results - len(sources)]
    return sources, states, species, note


def source_label(number, source):
    """e.g. "[3] Georgia – Hunting and Fishing Regulations | Section: Bass Limits" plus a link line."""
    state, title = source.get("state", ""), source.get("title") or source.get("doc", "")
    label = f"[{number}] {state} – {title}" if state else f"[{number}] {title}"
    if source.get("section"):
        label += f" | Section: {source['section']}"
    if source.get("link"):
        label += f"\nLink: {source['link']}"
    return label


def chunk_body(source):
    """The chunk text without its "State – Title / Section:" prefix, which the label already shows."""
    text = source["text"]
    title = source.get("title", "")
    if title and "\n\n" in text and title in text.split("\n", 1)[0]:
        return text.split("\n\n", 1)[1]
    return text


def print_search_scope(states, species, note):
    if states:
        print("States in question:", ", ".join(states), "(searching those and federal regulations)")
    else:
        print("No state named in the question; searching all documents")
    if species:
        print("Species:", ", ".join(species.values()), "(up to half the results are chunks tagged with it)")
    if note:
        print("Note:", note)


def given_species(class_keys):
    """--species as {class_key: common name}, or None to find the species in the question."""
    return species_tags.species_by_key(SPECIES_CSV, class_keys) if class_keys else None


def query(class_keys=None):
    print("query()")

    collection = get_collection()
    question = read_question()
    sources, states, species, note = retrieve(collection, question, n_results=5, species=given_species(class_keys))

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
    species = given_species(class_keys)
    sources, states, species, note = retrieve(collection, question, n_results=10, species=species)

    print("Question:", question)
    print_search_scope(states, species, note)
    print("Retrieved sources:")
    for number, source in enumerate(sources, 1):
        print(source_label(number, source).split("\n")[0])

    # Number and label every excerpt so the LLM can tell states apart and cite them
    excerpts = "\n\n".join(f"{source_label(number, source)}\n{chunk_body(source)}"
                             for number, source in enumerate(sources, 1))
    INPUT_PROMPT = f"Question: {question}\n\n"
    # A species given with --species (later, the classifier's answer) isn't in the question's text
    if class_keys:
        INPUT_PROMPT += f"Fish identified in the angler's photo: {', '.join(species.values())}\n\n"
    if note:
        INPUT_PROMPT += f"Note: {note}\n\n"
    INPUT_PROMPT += f"Retrieved regulation excerpts:\n\n{excerpts}"

    response = llm_client.models.generate_content(
        model=GENERATIVE_MODEL, contents=INPUT_PROMPT,
        config=types.GenerateContentConfig(
            system_instruction=SYSTEM_INSTRUCTION,
            temperature=0.2)
    )
    # Join the answer's text parts ourselves: response.text warns about the model's
    # non-text "thought" parts on every call
    parts = response.candidates[0].content.parts if response.candidates and response.candidates[0].content else []
    generated_text = "".join(part.text for part in parts or [] if part.text and not part.thought)

    print("\nLLM Response:", generated_text)

    # List the sources the answer cites ([2], [1][4] or [1, 4]) with their links
    cited = sorted({int(n) for group in re.findall(r"\[(\d+(?:\s*,\s*\d+)*)\]", generated_text)
                    for n in re.split(r"\s*,\s*", group)} & set(range(1, len(sources) + 1)))
    if cited:
        print("\nSources:")
        for number in cited:
            print(source_label(number, sources[number - 1]))
    else:
        print("\n(The answer cites no sources.)")


def get():
    print("get()")

    collection = get_collection()

    # Get documents with filters
    results = collection.get(
        limit=10
    )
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
        discover(args.states)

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
