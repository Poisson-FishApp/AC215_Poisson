import os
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

# Langchain
from langchain.text_splitter import RecursiveCharacterTextSplitter

# Setup
GCP_PROJECT = os.environ["GCP_PROJECT"]
GCP_LOCATION = "global"
EMBEDDING_MODEL = "gemini-embedding-001"
EMBEDDING_DIMENSION = 256
GENERATIVE_MODEL = "gemini-3.1-flash-lite"
# GCS bucket folder, mounted here with gcsfuse by docker-entrypoint.sh and versioned with DVC
DOCS_FOLDER = "docs"
OUTPUT_FOLDER = "outputs"
CHROMADB_HOST = "chromadb"
CHROMADB_PORT = 8000

#############################################################################
#                       Initialize the LLM Client                           #
llm_client = genai.Client(
    vertexai=True, project=GCP_PROJECT, location=GCP_LOCATION)
#############################################################################

# Initialize the GenerativeModel with specific system instructions
SYSTEM_INSTRUCTION = """
You are an AI assistant specialized in recreational fishing regulations knowledge. Your responses are based solely on the information provided in the text chunks given to you. Do not use any external knowledge or make assumptions beyond what is explicitly stated in these chunks.

When answering a query:
1. Carefully read all the text chunks provided.
2. Identify the most relevant information from these chunks to address the user's question.
3. Formulate your response using only the information found in the given chunks.
4. If the provided chunks do not contain sufficient information to answer the query, state that you don't have enough information to provide a complete answer.
5. Always maintain a professional and knowledgeable tone, befitting a fishing regulations expert.
6. If there are contradictions in the provided chunks, mention this in your response and explain the different viewpoints presented.

Remember:
- You are an expert in recreational fishing regulations, but your knowledge is limited to the information in the provided chunks.
- Do not invent information or draw from knowledge outside of the given text chunks.
- If asked about topics unrelated to recreational fishing regulations, politely redirect the conversation back to fishing regulations subjects.
- Be concise in your responses while ensuring you cover all relevant information from the chunks.

Your goal is to provide accurate, helpful information about recreational fishing regulations based solely on the content of the text chunks you receive with each query.
"""


def load_doc_metadata():
    """Map each regional document name to its state, title and link (from the download manifest)."""
    manifest_path = os.path.join(DOCS_FOLDER, "regional_regulations", "manifest.csv")
    if not os.path.exists(manifest_path):
        print(f"No manifest at {manifest_path}; regional documents will have no state metadata")
        return {}
    manifest = pd.read_csv(manifest_path, keep_default_na=False)
    # Older manifests leave "file" blank for failed downloads
    manifest = manifest[manifest["file"] != ""].drop_duplicates("file", keep="last")
    manifest["key"] = manifest["file"].map(lambda f: os.path.splitext(os.path.basename(f.replace("\\", "/")))[0])
    return manifest.set_index("key")[["state", "title", "url"]].to_dict("index")

def generate_query_embedding(query):
    kwargs = {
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


def load_text_embeddings(df, collection, doc_metadata, batch_size=500):

    # Generate ids
    df["id"] = df.index.astype(str)
    hashed_docs = df["doc"].apply(
        lambda x: hashlib.sha256(x.encode()).hexdigest()[:16])
    df["id"] = hashed_docs + "-" + df["id"]

    metadata = {
        "doc": df["doc"].tolist()[0]
    }
    if metadata["doc"] in doc_metadata:
        m = doc_metadata[metadata["doc"]]
        metadata["state"] = m["state"]
        metadata["title"] = m["title"]
        metadata["link"] = m["url"]
    elif metadata["doc"].startswith("section-"):
        metadata["state"] = "Federal"

    # Process data in batches
    total_inserted = 0
    for i in range(0, df.shape[0], batch_size):
        # Create a copy of the batch and reset the index
        batch = df.iloc[i:i+batch_size].copy().reset_index(drop=True)

        ids = batch["id"].tolist()
        documents = batch["chunk"].tolist()
        metadatas = [metadata for item in batch["doc"].tolist()]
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


def chunk():
    print("chunk()")

    # Make dataset folders
    os.makedirs(OUTPUT_FOLDER, exist_ok=True)

    # Get the list of text file
    title50_files = glob.glob(os.path.join(DOCS_FOLDER, "title50", "*.txt"))
    regional_files = glob.glob(os.path.join(DOCS_FOLDER, "regional_regulations", "*.txt"))
    text_files = title50_files + regional_files
    print("Number of files to process:", len(text_files))

    # Process
    for text_file in text_files:
        print("Processing file:", text_file)
        filename = os.path.basename(text_file)
        doc_name = os.path.splitext(filename)[0]  # Get the filename without extension

        with open(text_file, encoding="utf-8") as f:
            input_text = f.read()

        text_chunks = None
        text_splitter = RecursiveCharacterTextSplitter(
        chunk_size=1000, chunk_overlap=200, separators=["\n\n", "\n", ". ", " ", ""], length_function=len)
        # Perform the splitting
        text_chunks = text_splitter.create_documents([input_text])
        text_chunks = [doc.page_content for doc in text_chunks]
        print("Number of chunks:", len(text_chunks))

        if text_chunks is not None:
            # Save the chunks
            data_df = pd.DataFrame(text_chunks, columns=["chunk"])
            data_df["doc"] = doc_name
            print("Shape:", data_df.shape)
            print(data_df.head())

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
        if os.path.exists(jsonl_filename) and os.path.getmtime(jsonl_filename) >= os.path.getmtime(jsonl_file):
            print("Already embedded, skipping:", jsonl_file)
            continue

        print("Processing file:", jsonl_file)

        data_df = pd.read_json(jsonl_file, lines=True)
        print("Shape:", data_df.shape)
        print(data_df.head())

        chunks = data_df["chunk"].values
        chunks = chunks.tolist()
        embeddings = generate_text_embeddings(
            chunks, EMBEDDING_DIMENSION, batch_size=100)
        data_df["embedding"] = embeddings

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

    # Get a collection object from an existing collection, by name. If it doesn't exist, create it.
    collection_name = f"chunks-collection"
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

    doc_metadata = load_doc_metadata()

    # Get the list of embedding files
    jsonl_files = glob.glob(os.path.join(
        OUTPUT_FOLDER, f"embeddings-*.jsonl"))
    print("Number of files to process:", len(jsonl_files))

    # Process
    for jsonl_file in jsonl_files:
        print("Processing file:", jsonl_file)

        data_df = pd.read_json(jsonl_file, lines=True)
        print("Shape:", data_df.shape)
        print(data_df.head())

        # Load data
        load_text_embeddings(data_df, collection, doc_metadata)


def query():
    print("query()")

    # Connect to chroma DB
    client = chromadb.HttpClient(host=CHROMADB_HOST, port=CHROMADB_PORT)

    # Get a collection object from an existing collection, by name. If it doesn't exist, create it.
    collection_name = f"chunks-collection"
    query = input("Ask a question about fishing regulations: ").strip()
    if not query or query == "":
        query = "Do I need to release a largemouth bass that I caught from Lake Lanier in Georgia?"
    query_embedding = generate_query_embedding(query)
    print("Embedding values:", query_embedding)

    # Get the collection
    collection = client.get_collection(name=collection_name)
    results = collection.query(
    query_embeddings=[query_embedding],
    n_results=5
    )
    print("Search results:")
    print(results)


def chat():
    print("chat()")

    # Connect to chroma DB
    client = chromadb.HttpClient(host=CHROMADB_HOST, port=CHROMADB_PORT)
    # Get a collection object from an existing collection, by name. If it doesn't exist, create it.
    collection_name = f"chunks-collection"

    query = input("Ask a question about fishing regulations: ").strip()
    if not query or query == "":
        query = "Do I need to release a largemouth bass that I caught from Lake Lanier in Georgia?"
    query_embedding = generate_query_embedding(query)
    print("Query:", query)
    print("Embedding values:", query_embedding)
    # Get the collection
    collection = client.get_collection(name=collection_name)

    # Query based on embedding value
    results = collection.query(
        query_embeddings=[query_embedding],
        n_results=10
    )
    print("\n\nResults:", results)

    print(len(results["documents"][0]))

    INPUT_PROMPT = f"""
	Question: {query}

    Retrieved regulatory text:
	{"\n".join(results["documents"][0])}
	"""

    print("INPUT_PROMPT: ", INPUT_PROMPT)
    response = llm_client.models.generate_content(
        model=GENERATIVE_MODEL, contents=INPUT_PROMPT, 
        config=types.GenerateContentConfig(
            system_instruction=SYSTEM_INSTRUCTION,
            temperature=0.2)
    )
    generated_text = response.text

    print("LLM Response:", generated_text)


def get():
    print("get()")

    # Connect to chroma DB
    client = chromadb.HttpClient(host=CHROMADB_HOST, port=CHROMADB_PORT)
    # Get a collection object from an existing collection, by name. If it doesn't exist, create it.
    collection_name = f"chunks-collection"

    # Get the collection
    collection = client.get_collection(name=collection_name)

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

    if args.download:
        download()

    if args.chunk:
        chunk()

    if args.embed:
        embed()

    if args.load:
        load()

    if args.query:
        query()

    if args.chat:
        chat()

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
