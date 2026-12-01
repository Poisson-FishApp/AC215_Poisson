"""Stand-ins for ChromaDB in the chat tests: a few regulation chunks and a collection that filters them
the way ChromaDB's where clauses do."""

CHUNKS = [
    {
        "id": "fl-1",
        "text": "Florida – Saltwater Regulations\nSection: Dolphin\n\nDolphin: 5 per person.",
        "state": "Florida",
        "title": "Saltwater Regulations",
        "section": "Dolphin",
        "link": "https://fl.example/regs",
        "sp_dolphin": True,
    },
    {
        "id": "fed-1",
        "text": "Federal – 50 CFR PART 622\nSection: § 622.37 Size limits.\n\nDolphin, 20 inches.",
        "state": "Federal",
        "title": "50 CFR PART 622",
        "section": "§ 622.37 Size limits.",
        "link": "https://www.ecfr.gov/current/title-50/section-622.37",
    },
    {
        "id": "ga-1",
        "text": "Georgia – Fishing Regulations\nSection: Licenses\n\nA license is required.",
        "state": "Georgia",
        "title": "Fishing Regulations",
        "section": "Licenses",
        "link": "",
    },
]


def matches(meta, where):
    """Enough of ChromaDB's where filters for chat.retrieve(): $in, equality, $and, $or."""
    if not where:
        return True
    if "$and" in where:
        return all(matches(meta, w) for w in where["$and"])
    if "$or" in where:
        return any(matches(meta, w) for w in where["$or"])
    ((key, condition),) = where.items()
    if isinstance(condition, dict):
        return meta.get(key) in condition["$in"]
    return meta.get(key) == condition


class FakeCollection:
    def __init__(self, chunks=CHUNKS):
        self.chunks, self.queries = chunks, []

    def get(self, where=None, limit=None):
        return {"ids": [c["id"] for c in self.chunks if matches(c, where)][:limit]}

    def query(self, query_embeddings, n_results, where=None):
        self.queries.append(where)
        found = [c for c in self.chunks if matches(c, where)][:n_results]
        metas = [{k: v for k, v in c.items() if k not in ("id", "text")} for c in found]
        return {
            "ids": [[c["id"] for c in found]],
            "documents": [[c["text"] for c in found]],
            "metadatas": [metas],
            "distances": [[0.1 * i for i in range(len(found))]],
        }

    def count(self):
        return len(self.chunks)
