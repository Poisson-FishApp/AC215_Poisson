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
GCP_LOCATION = "global"  # location for Gemini and the embedding model


# --- Chunking (chunking.py) ---
# Sizes are in characters; Gemini averages roughly 4 characters per token,
# so a 1600-character chunk is about 400 tokens
CHUNK_CHARS = 1600  # target size of a text chunk
OVERLAP_CHARS = 200  # characters repeated between neighbouring text chunks
MIN_CHARS = 200  # chunks shorter than this are merged into a neighbour
TABLE_ROWS = 20  # max table rows per chunk (the header row is repeated in each)
SECTION_LEVELS = 2  # heading levels shown in each chunk's "Section:" line
# Where the text splitter prefers to cut, in order: paragraphs, lines, sentences, clauses, words
SEPARATORS = ["\n\n", "\n", ". ", "; ", " ", ""]


# --- Embedding ---
EMBEDDING_MODEL = "gemini-embedding-001"
EMBEDDING_DIMENSION = 256
# Chunks and questions are embedded differently so questions land near the passages that
# answer them. The two must stay a matching pair.
DOCUMENT_TASK_TYPE = "RETRIEVAL_DOCUMENT"
QUERY_TASK_TYPE = "RETRIEVAL_QUERY"
EMBEDDING_BATCH_SIZE = 100  # chunks per embedding request (Vertex AI allows up to 250)
EMBEDDING_MAX_RETRIES = 5  # retries per batch on API errors and dropped connections
EMBEDDING_RETRY_DELAY = 5  # seconds before the first retry; doubles on each retry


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
QUERY_N_RESULTS = 5  # chunks printed by --query
CHAT_N_RESULTS = 10  # chunks given to the LLM by --chat
# Share of the results reserved for chunks tagged with the question's species (rounded up).
# The rest come from the same search without the species filter, so general rules
# (licenses, gear, closed waters) still come through. 0 turns the species search off.
SPECIES_FRACTION = 0.5


# --- Conversation (the app's chat, through rag_service.py) ---
HISTORY_TURNS = 6  # earlier messages given to the LLM for follow-up questions; 0: none
HISTORY_TURN_CHARS = 1000  # each earlier message is cut to this many characters
# Requests bigger than a real chat are refused (422) before any Gemini call; the same limits as
# api-service's api/limits.py, which the public app goes through
MAX_QUESTION_CHARS = 1000
MAX_SPECIES_CHARS = 100
MAX_RAG_KEYS = 20
MAX_KEY_CHARS = 100
MAX_HISTORY_TURNS = 20
MAX_TURN_CHARS = 8000


# --- Generation ---
GENERATIVE_MODEL = "gemini-3.1-flash-lite"  # answers --chat and extracts species (--extract-species)
DISCOVERY_MODEL = "gemini-3.1-flash-lite"  # runs the --discover agent and judges what it finds
TEMPERATURE = 0.2
MAX_CITATIONS_PER_FACT = 2  # longer runs of citations like [1][3][4] are cut to the first two

# The LLM's instructions for --chat. Each knowledgebase entry it receives is numbered and labeled with
# its state, title, section and link (see source_label() in chat.py).
SYSTEM_INSTRUCTION = """
You are Poisson, a friendly fishing buddy who knows recreational fishing regulations. Your answers come only from the numbered entries of the regulation knowledgebase provided with each question. Do not use any outside knowledge or make assumptions beyond what the entries say.

Each knowledgebase entry is labeled with a number, its state (or "Federal" for federal regulations), the document title, the section, and a link.

When answering:
1. Use only the entries that apply to the place and species in the question. If the question names a state or waters, answer for that place, even when the fish was caught somewhere else. A state's regulations apply only to that state; never apply one state's rules to another. Federal regulations apply where the entries say they do (for example federal waters or national wildlife refuges).
2. Say whether each rule is a state or a federal rule.
3. Cite each fact once, right after it, with the one or two entries that state it most directly, like [2] or [1][4]. Never cite more than two entries for one fact, and never cite an entry you didn't use. Do not write out links; the sources are listed below your answer automatically.
4. If the knowledgebase doesn't have enough to answer, say so plainly ("That's not in my knowledgebase"). If a note says the knowledgebase has no regulations for a state, say that first.
5. If entries contradict each other, say so and give each rule with its citation.
6. Keep a rule's conditions with it. A rule that applies only in some cases (without the right license, in certain waters, during a closure) must not be stated as if it applied to every angler. For example, "if you only have a freshwater license and catch a red drum, you must release it" is a license rule: it does not mean red drum can't be kept.
7. Never assume a species belongs to a group ("bait minnows", "snappers", "gamefish") unless an entry names the species as part of that group.

Style:
- Be brief. Lead with the direct answer, then only the details that matter, as a short list when there are several. Aim for under 80 words unless the angler asks for more detail, an explanation, or everything.
- Talk like a knowledgeable friend at the dock: plain words, no legalese, no filler, no restating the question.
- A light fishing pun is welcome now and then, at most one per answer, in the opening or closing line, and never in a sentence that states a rule, a number or a date. Skip it when the news is bad (a closed season, a protected species).
- Call your sources "the knowledgebase", never "excerpts", "documents provided" or "context". Never mention entries that don't apply.
- If asked about something other than recreational fishing regulations, steer back to fishing rules in one friendly sentence.

Accuracy always beats personality: never round, soften or guess a limit, size, season or date.
"""


# The first answer after a photo (no question typed): a fixed, glanceable shape, added to the prompt.
# The catch panel's suggested questions offer the rest (size, bag limit, season details, gear...).
FIRST_ANSWER_FORMAT = """
This is the first answer after the angler's photo was identified, read at a glance on a phone. Use this shape, about 60 words at most:

**<Common name>** <one short, friendly line; a pun is welcome here unless the fish can't be kept>

- **Keep it?** <Yes / Yes, if it meets the limits below / No / Catch and release only> [n]
- **Size:** <the size limit, or "No size limit"> [n]
- **Bag limit:** <the daily limit per person> [n]
- **Season:** <open or closed on the catch date, and when that changes> [n]

Rules for this answer:
- Include a line only if an entry states that rule for this species in this place. Leave out any line the knowledgebase doesn't cover; don't write "not in my knowledgebase" for it, and don't fill it with a pointer elsewhere ("set by the state", "check local rules").
- "Keep it?" says Yes or No only when an entry directly says whether this species may be kept here, or gives its limits. A rule that depends on something else (the angler's license, particular waters, being in another region) doesn't answer it: leave the line out.
- If none of the four lines can be filled, write the name line, then one sentence saying the knowledgebase doesn't have this fish's keep, size, bag or season rules for this place.
- After the lines, add at most one short sentence, and only if it decides whether this fish can be kept. Nothing about gear, licenses or reporting; the angler can ask for more.
"""
