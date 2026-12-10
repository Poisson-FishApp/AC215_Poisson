"""Answer fishing-regulations questions from the documents in ChromaDB.

Shared by cli.py (`--query`, `--chat`) and rag_service.py (the `/chat` server api-service calls):
- retrieve(): the chunks closest to a question, filtered by state and preferring the species' chunks
- answer(): retrieve, then ask Gemini for an answer that cites the chunks it used

Tunable settings (models, number of chunks, prompt) are in rag_config.py.
"""

import math
import os
import re
from functools import lru_cache

import chromadb
import pandas as pd
import species_tags
from google import genai
from google.genai import types
from rag_config import (
    CHAT_N_RESULTS,
    CHROMADB_HOST,
    CHROMADB_PATH,
    CHROMADB_PORT,
    COLLECTION_NAME,
    EMBEDDING_DIMENSION,
    EMBEDDING_MODEL,
    FIRST_ANSWER_FORMAT,
    GCP_LOCATION,
    GENERATIVE_MODEL,
    HISTORY_TURN_CHARS,
    HISTORY_TURNS,
    MAX_CITATIONS_PER_FACT,
    QUERY_TASK_TYPE,
    SPECIES_FRACTION,
    SYSTEM_INSTRUCTION,
    TEMPERATURE,
)

GCP_PROJECT = os.environ["GCP_PROJECT"]
REGIONAL_CSV = os.path.join(os.path.dirname(os.path.abspath(__file__)), "regs_data_input", "regional_regulations.csv")
# Species lists from --resolve-species, versioned with DVC (species.dvc); rag_service.py downloads
# them from gs://<bucket>/species/ when they're missing
SPECIES_FOLDER = "species"
SPECIES_CSV = os.path.join(SPECIES_FOLDER, "species.csv")
SPECIES_NAMES_CSV = os.path.join(SPECIES_FOLDER, "species_names.csv")

US_STATES = [
    "Alabama",
    "Alaska",
    "Arizona",
    "Arkansas",
    "California",
    "Colorado",
    "Connecticut",
    "Delaware",
    "Florida",
    "Georgia",
    "Hawaii",
    "Idaho",
    "Illinois",
    "Indiana",
    "Iowa",
    "Kansas",
    "Kentucky",
    "Louisiana",
    "Maine",
    "Maryland",
    "Massachusetts",
    "Michigan",
    "Minnesota",
    "Mississippi",
    "Missouri",
    "Montana",
    "Nebraska",
    "Nevada",
    "New Hampshire",
    "New Jersey",
    "New Mexico",
    "New York",
    "North Carolina",
    "North Dakota",
    "Ohio",
    "Oklahoma",
    "Oregon",
    "Pennsylvania",
    "Rhode Island",
    "South Carolina",
    "South Dakota",
    "Tennessee",
    "Texas",
    "Utah",
    "Vermont",
    "Virginia",
    "Washington",
    "West Virginia",
    "Wisconsin",
    "Wyoming",
    "Puerto Rico",
    "U.S. Virgin Islands",
    "Guam",
    "American Samoa",
    "Northern Mariana Islands",
]
STATE_RE = re.compile(
    r"\b(" + "|".join(re.escape(st) for st in sorted(US_STATES, key=len, reverse=True)) + r")\b", re.IGNORECASE
)
# Citations in an answer: [2], [1][4] or [1, 4]
CITATION_RE = re.compile(r"\[(\d+(?:\s*,\s*\d+)*)\]")
# A run of single citations side by side, as renumber_citations writes them: [1][3] or [1] [3]
CITATION_RUN_RE = re.compile(r"\[\d+\](?:\s*\[\d+\])*")

OUTSIDE_US_ANSWER = (
    "This catch is outside US waters, so US federal and state fishing regulations don't apply. "
    "Check the rules of the country whose waters you're fishing in."
)
NO_ANSWER = "Sorry, I couldn't find an answer in my knowledgebase. Please try rephrasing the question."

llm_client = genai.Client(vertexai=True, project=GCP_PROJECT, location=GCP_LOCATION)


def generate_query_embedding(query):
    response = llm_client.models.embed_content(
        model=EMBEDDING_MODEL,
        contents=query,
        config=types.EmbedContentConfig(task_type=QUERY_TASK_TYPE, output_dimensionality=EMBEDDING_DIMENSION),
    )
    return response.embeddings[0].values


_embedded_client = None


def embedded_client(path):
    """A ChromaDB opened in-process from a local folder (no server), shared by every request.

    Telemetry is off: it would only send anonymous usage pings from inside Cloud Run."""
    from chromadb.config import Settings

    return chromadb.PersistentClient(path=path, settings=Settings(anonymized_telemetry=False))


def get_collection():
    """The collection, embedded from CHROMADB_PATH if it's set, otherwise from the ChromaDB server.

    The server is looked up on every call (`cli.py --load` deletes and recreates the collection);
    the embedded index is read-only, so its client is opened once and kept."""
    global _embedded_client
    if CHROMADB_PATH:
        if _embedded_client is None:
            _embedded_client = embedded_client(CHROMADB_PATH)
        return _embedded_client.get_collection(name=COLLECTION_NAME)
    client = chromadb.HttpClient(host=CHROMADB_HOST, port=CHROMADB_PORT)
    return client.get_collection(name=COLLECTION_NAME)


def detect_states(question):
    """States named in the question, in the order they appear (canonical spelling)."""
    canonical = {st.lower(): st for st in US_STATES}
    states = []
    for match in STATE_RE.findall(question):
        state = canonical[match.lower()]
        if state not in states:
            states.append(state)
    return states


@lru_cache(maxsize=1)
def federal_states():
    """State labels of federal documents: "Federal" (Title 50) plus federal guides in the regional CSV."""
    regional = pd.read_csv(REGIONAL_CSV, encoding="utf-8-sig")
    return sorted({"Federal"} | {str(st).strip() for st in regional["state"] if str(st).startswith("Federal")})


def search(collection, embedding, n_results, where):
    results = collection.query(query_embeddings=[embedding], n_results=n_results, where=where)
    return [
        {"id": id_, "text": doc, "distance": dist, **(meta or {})}
        for id_, doc, meta, dist in zip(
            results["ids"][0], results["documents"][0], results["metadatas"][0], results["distances"][0]
        )
    ]


def retrieve(collection, question, n_results, species=None, states=None):
    """Find the chunks closest to the question.

    states: search only these states and federal documents; None: the states the question names
    (no states named: all documents). species: {class_key: common name}; None: the species the
    question names. Up to SPECIES_FRACTION of the results (half by default) come from chunks
    tagged with the species, and the rest from the same search without the tags, so rules that
    never name the species (licenses, gear) still come through. Returns (sources, states,
    species, note); note explains any state with no documents.
    """
    if states is None:
        states = detect_states(question)
    where, note = None, ""
    if states:
        available = [st for st in states if collection.get(where={"state": st}, limit=1)["ids"]]
        missing = [st for st in states if st not in available]
        if missing:
            searched = f"{', '.join(available)} and federal" if available else "federal"
            note = (
                f"The documents contain no regulations for {', '.join(missing)}, "
                f"so only {searched} regulations were searched."
            )
        where = {"state": {"$in": available + federal_states()}}

    if species is None:
        species = species_tags.question_species(question, states, SPECIES_CSV, SPECIES_NAMES_CSV)
    embedding = generate_query_embedding(question)
    sources = []
    if species and SPECIES_FRACTION > 0:
        # Untagged states and federal documents match nothing here; the search below covers them
        tagged = [{species_tags.tag(key): True} for key in species]
        species_where = tagged[0] if len(tagged) == 1 else {"$or": tagged}
        if where:
            species_where = {"$and": [where, species_where]}
        sources = search(collection, embedding, math.ceil(n_results * SPECIES_FRACTION), species_where)
    seen = {source["id"] for source in sources}
    others = [source for source in search(collection, embedding, n_results, where) if source["id"] not in seen]
    sources += others[: n_results - len(sources)]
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


def species_names(class_keys):
    """{class_key: common name} for the classifier's rag_keys. Keys missing from species.csv (or
    no species.csv) fall back to the key with spaces, so a stale list never fails a question."""
    common = {}
    if os.path.exists(SPECIES_CSV):
        table = species_tags.read_species_csv(SPECIES_CSV)
        common = dict(zip(table["class_key"], table["common_name"]))
    return {key: common.get(key) or key.replace("_", " ") for key in class_keys}


def describe_location(location):
    """The catch's place for the prompt, and the states whose documents to search.

    location: {"jurisdiction", "kind", "nearest_state", "catch_date"} as location-service gives it.
    In federal waters, the state the angler lands in matters too (its landing rules), so its
    documents are searched along with the federal ones.
    """
    kind, jurisdiction = location.get("kind"), location.get("jurisdiction", "")
    nearest = location.get("nearest_state")
    if kind == "state":
        return f"{jurisdiction} (state waters)", [jurisdiction]
    if kind == "federal":
        region = jurisdiction.removeprefix("Federal - ")
        text = f"federal waters ({region} region)"
        if nearest:
            text += f", landing in {nearest}"
        return text, [nearest] if nearest else []
    return "outside US waters", []


def cited_numbers(text, n_sources):
    """The entry numbers an answer cites, in order of first citation."""
    numbers = []
    for group in CITATION_RE.findall(text):
        for number in re.split(r"\s*,\s*", group):
            number = int(number)
            if 1 <= number <= n_sources and number not in numbers:
                numbers.append(number)
    return numbers


def renumber_citations(text, mapping):
    """Rewrite citations with new numbers (mapping {old: new}); numbers not in mapping are dropped."""

    def replace(match):
        new = [str(mapping[int(n)]) for n in re.split(r"\s*,\s*", match.group(1)) if int(n) in mapping]
        return "".join(f"[{n}]" for n in new)

    return CITATION_RE.sub(replace, text)


def tidy_citations(text, limit=MAX_CITATIONS_PER_FACT):
    """Each run of side-by-side citations without repeats and at most `limit` long: "[1][2][1][3]" -> "[1][2]".
    Repeats appear when several chunks of one document are merged into one source (merge_sources)."""

    def tidy(match):
        numbers = list(dict.fromkeys(re.findall(r"\d+", match.group(0))))[:limit]
        return "".join(f"[{n}]" for n in numbers)

    return CITATION_RUN_RE.sub(tidy, text)


def source_key(source):
    """Chunks of the same document are one source to the angler: its link, else its state and title."""
    return source.get("link") or (source.get("state", ""), source.get("title") or source.get("doc", ""))


def merge_sources(cited):
    """The cited chunks as the sources the angler sees: one per document, in order of first citation,
    with the sections cited from it listed together. Returns (sources, mapping {chunk position: source
    number}), positions and numbers both counted from 1."""
    sources, number_of, mapping = [], {}, {}
    for position, chunk in enumerate(cited, 1):
        key = source_key(chunk)
        if key not in number_of:
            number_of[key] = len(sources) + 1
            sources.append({**chunk, "sections": []})
        merged = sources[number_of[key] - 1]
        section = chunk.get("section", "")
        if section and section not in merged["sections"]:
            merged["sections"].append(section)
        mapping[position] = number_of[key]
    for source in sources:
        source["section"] = "; ".join(source.pop("sections")[:3])
    return sources, mapping


def build_prompt(
    question,
    sources,
    species=None,
    identified=False,
    place=None,
    catch_date=None,
    note="",
    history=(),
    first=False,
    asked_states=(),
):
    """The user prompt: recent conversation, the question, what's known about the catch, the
    knowledgebase entries; for the first answer after a photo (first=True), its short format.
    asked_states: states the question names that aren't where the fish was caught, which the
    answer is about instead."""
    prompt = ""
    recent = [turn for turn in history if turn.get("text")][-HISTORY_TURNS:] if HISTORY_TURNS else []
    if recent:
        lines = [
            f"{'Angler' if turn['role'] == 'user' else 'Assistant'}: {turn['text'][:HISTORY_TURN_CHARS]}"
            for turn in recent
        ]
        prompt += "Conversation so far (for context; answer only the new question):\n" + "\n".join(lines) + "\n\n"
    prompt += f"Question: {question}\n\n"
    if identified and species:
        prompt += f"Fish identified in the angler's photo: {', '.join(species.values())}\n\n"
    if place:
        prompt += f"Where the fish was caught: {place}\n\n"
    if asked_states:
        prompt += (
            f"The question asks about {', '.join(asked_states)}: answer for there, from its entries, "
            "and don't mention where the fish was caught.\n\n"
        )
    if catch_date:
        prompt += f"Catch date: {catch_date} (use it to decide which seasons and dated rules apply)\n\n"
    if note:
        prompt += f"Note: {note}\n\n"
    if first:
        prompt += FIRST_ANSWER_FORMAT.strip() + "\n\n"
    entries = "\n\n".join(
        f"{source_label(number, source)}\n{chunk_body(source)}" for number, source in enumerate(sources, 1)
    )
    return prompt + f"Knowledgebase entries:\n\n{entries}"


def generate(prompt):
    response = llm_client.models.generate_content(
        model=GENERATIVE_MODEL,
        contents=prompt,
        config=types.GenerateContentConfig(system_instruction=SYSTEM_INSTRUCTION, temperature=TEMPERATURE),
    )
    # Join the answer's text parts ourselves: response.text warns about the model's
    # non-text "thought" parts on every call
    parts = response.candidates[0].content.parts if response.candidates and response.candidates[0].content else []
    return "".join(part.text for part in parts or [] if part.text and not part.thought).strip()


def answer(
    question=None, species=None, rag_keys=None, location=None, history=(), collection=None, n_results=CHAT_N_RESULTS
):
    """Answer a regulations question with the knowledgebase entries it cites.

    question: the angler's question; None for the first answer after a photo (then species is needed).
    species: the identified fish's display name; rag_keys: its class keys from the classifier (the
    species tags to prefer). location: the confirmed catch location (see describe_location).
    history: earlier turns, [{"role": "user" | "bot", "text"}].

    Returns {"answer", "sources", "retrieved", "states", "species", "note"}: sources are the documents
    the answer cites (chunks of one document merged), renumbered [1], [2], ... in order of first
    citation, with at most MAX_CITATIONS_PER_FACT side by side; retrieved is every chunk the LLM was given.
    """
    location = location or {}
    if location.get("kind") == "none":
        return {"answer": OUTSIDE_US_ANSWER, "sources": [], "retrieved": [], "states": [], "species": {}, "note": ""}

    # The classifier's keys select tagged chunks; a name without keys (e.g. from the CNN) is
    # matched like a name in a question
    if rag_keys:
        species_map = species_names(rag_keys)
    elif species:
        species_map = species_tags.question_species(species, [], SPECIES_CSV, SPECIES_NAMES_CSV)
    else:
        species_map = None
    fish = ", ".join(species_map.values()) if species_map else species
    identified = bool(species or rag_keys)

    place, location_states = describe_location(location) if location else (None, [])
    first = question is None
    if first:
        if not fish:
            raise ValueError("Send a question or a species")
        where = f" in {place}" if place else ""
        question = f"I caught a {fish}{where}. Can I keep it? What are the size limits, bag limits and seasons for it?"

    # States named in the question win over the catch location ("what about in Georgia?")
    named_states = detect_states(question)
    states = named_states or location_states
    asked_states = [state for state in named_states if state not in location_states]
    # The fish's name helps the search even when the question doesn't repeat it
    search_text = question if not fish or fish.lower() in question.lower() else f"{question} ({fish})"

    collection = collection or get_collection()
    sources, states, species_map, note = retrieve(
        collection, search_text, n_results, species=species_map, states=states
    )
    prompt = build_prompt(
        question,
        sources,
        species=species_map or ({fish: fish} if fish else None),
        identified=identified,
        place=place,
        catch_date=location.get("catch_date"),
        note=note,
        history=history,
        first=first,
        asked_states=asked_states,
    )
    text = generate(prompt) or NO_ANSWER

    cited = cited_numbers(text, len(sources))
    merged, position_to_source = merge_sources([sources[old - 1] for old in cited])
    mapping = {old: position_to_source[position] for position, old in enumerate(cited, 1)}
    return {
        "answer": tidy_citations(renumber_citations(text, mapping)),
        "sources": merged,
        "retrieved": sources,
        "states": states,
        "species": species_map or {},
        "note": note,
    }
