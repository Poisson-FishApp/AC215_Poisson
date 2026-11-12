"""Settings for the regulation RAG pipeline, in one place so they're easy to tune.

Imported by cli.py and chunking.py. The repo is mounted into the llm-rag container, so edits
here apply on the next `python cli.py ...` without rebuilding the image.

What a change needs before it takes effect:
- Chunking: rerun `--pipeline` (chunk -> embed -> load); only chunks that changed are re-embedded.
- EMBEDDING_MODEL, EMBEDDING_DIMENSION or the task types: rerun `--embed` and `--load`; every
  file is re-embedded (Vertex AI calls).
- Retrieval, conversation and generation: nothing for `--query` / `--chat`; restart rag-service
  for the app (`docker compose restart rag-service`).
"""
import os

# --- Vertex AI ---
GCP_LOCATION = "global"            # location for Gemini and the embedding model


# --- Chunking (chunking.py) ---
# Sizes are in characters; Gemini averages roughly 4 characters per token,
# so a 1600-character chunk is about 400 tokens
CHUNK_CHARS = 1600                 # target size of a text chunk
OVERLAP_CHARS = 200                # characters repeated between neighbouring text chunks
MIN_CHARS = 200                    # chunks shorter than this are merged into a neighbour
TABLE_ROWS = 20                    # max table rows per chunk (the header row is repeated in each)
SECTION_LEVELS = 2                 # heading levels shown in each chunk's "Section:" line
# Where the text splitter prefers to cut, in order: paragraphs, lines, sentences, clauses, words
SEPARATORS = ["\n\n", "\n", ". ", "; ", " ", ""]


# --- Embedding ---
EMBEDDING_MODEL = "gemini-embedding-001"
EMBEDDING_DIMENSION = 256
# Chunks and questions are embedded differently so questions land near the passages that
# answer them. The two must stay a matching pair.
DOCUMENT_TASK_TYPE = "RETRIEVAL_DOCUMENT"
QUERY_TASK_TYPE = "RETRIEVAL_QUERY"
EMBEDDING_BATCH_SIZE = 100         # chunks per embedding request (Vertex AI allows up to 250)
EMBEDDING_MAX_RETRIES = 5          # retries per batch on API errors and dropped connections
EMBEDDING_RETRY_DELAY = 5          # seconds before the first retry; doubles on each retry


# --- Vector database ---
# Two ways to reach the index, chosen from the environment:
# - ChromaDB server (default; docker compose): CHROMADB_HOST / CHROMADB_PORT
# - Embedded (Cloud Run, Kubernetes): CHROMADB_PATH, a local folder rag-service opens in-process.
#   rag-service fills it at startup with the RAG_INDEX that `cli.py --publish-index` uploaded to
#   gs://<bucket>/chromadb/ ("latest", or a pinned index_<timestamp>)
CHROMADB_HOST = os.environ.get("CHROMADB_HOST", "chromadb")
CHROMADB_PORT = int(os.environ.get("CHROMADB_PORT", "8000"))
CHROMADB_PATH = os.environ.get("CHROMADB_PATH") or None
RAG_INDEX = os.environ.get("RAG_INDEX", "latest")
COLLECTION_NAME = "chunks-collection"


# --- Retrieval ---
QUERY_N_RESULTS = 5                # chunks printed by --query
CHAT_N_RESULTS = 10                # chunks given to the LLM by --chat
# Share of the results reserved for chunks tagged with the question's species (rounded up).
# The rest come from the same search without the species filter, so general rules
# (licenses, gear, closed waters) still come through. 0 turns the species search off.
SPECIES_FRACTION = 0.5


# --- Conversation (the app's chat, through rag_service.py) ---
HISTORY_TURNS = 6                  # earlier messages given to the LLM for follow-up questions; 0: none
HISTORY_TURN_CHARS = 1000          # each earlier message is cut to this many characters
# Requests bigger than a real chat are refused (422) before any Gemini call; the same limits as
# api-service's api/limits.py, which the public app goes through
MAX_QUESTION_CHARS = 1000
MAX_SPECIES_CHARS = 100
MAX_RAG_KEYS = 20
MAX_KEY_CHARS = 100
MAX_HISTORY_TURNS = 20
MAX_TURN_CHARS = 8000


# --- Generation ---
GENERATIVE_MODEL = "gemini-3.1-flash-lite"   # answers --chat and extracts species (--extract-species)
DISCOVERY_MODEL = "gemini-3.1-flash-lite"    # runs the --discover agent and judges what it finds
TEMPERATURE = 0.2

# The LLM's instructions for --chat. Each excerpt it receives is numbered and labeled with its
# state, title, section and link (see source_label() in cli.py).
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
