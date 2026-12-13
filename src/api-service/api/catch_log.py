"""Each signed-in angler's catch log, kept in Firestore under their Google account.

Layout: users/<account id>/catches/<entry id>, one document per catch, the account id being Google's
stable `sub` from the angler's verified ID token (user_auth.py), never anything the request says. So
an angler only ever reaches their own catches.

An entry is what the frontend's log keeps (src/frontend/src/hooks/useCatchLog.js): species, place,
date, note, and a small JPEG of the photo as a data URL (~20-40 KB; a Firestore document holds 1 MB).

CATCH_LOG=memory keeps the logs in this process instead (the tests, docker compose without Google
credentials); the default, firestore, uses the project's (default) Firestore database with the
service's own credentials (on GKE, api-service's Google service account, through Workload Identity).
"""

import os
import threading

CATCH_LOG = os.environ.get("CATCH_LOG", "firestore")
PROJECT = os.environ.get("GCP_PROJECT") or None
MAX_ENTRIES = 300  # per angler: a season of fishing (the frontend keeps the same cap)


class LogFull(Exception):
    """The angler already has MAX_ENTRIES catches."""


class MemoryStore:
    """The logs in a dict: account id -> entry id -> entry."""

    def __init__(self):
        self._logs = {}
        self._lock = threading.Lock()

    def list(self, user_id):
        with self._lock:
            entries = list(self._logs.get(user_id, {}).values())
        return sorted(entries, key=lambda e: e.get("savedAt") or "", reverse=True)

    def get(self, user_id, entry_id):
        with self._lock:
            entry = self._logs.get(user_id, {}).get(entry_id)
        return dict(entry) if entry else None

    def put(self, user_id, entry):
        with self._lock:
            log = self._logs.setdefault(user_id, {})
            if entry["id"] not in log and len(log) >= MAX_ENTRIES:
                raise LogFull()
            log[entry["id"]] = dict(entry)

    def put_many(self, user_id, entries):
        """Add entries whose ids aren't in the log yet (an import: running it twice adds nothing)."""
        with self._lock:
            log = self._logs.setdefault(user_id, {})
            new = [e for e in entries if e["id"] not in log][: max(0, MAX_ENTRIES - len(log))]
            for entry in new:
                log[entry["id"]] = dict(entry)
        return len(new)

    def delete(self, user_id, entry_id):
        with self._lock:
            return self._logs.get(user_id, {}).pop(entry_id, None) is not None

    def delete_all(self, user_id):
        with self._lock:
            return len(self._logs.pop(user_id, {}))


class FirestoreStore:
    """users/<account id>/catches/<entry id> in the project's (default) Firestore database."""

    def __init__(self, client=None):
        if client is None:
            from google.cloud import firestore  # imported here: only when the log is used

            client = firestore.Client(project=PROJECT)
        self.db = client

    def _catches(self, user_id):
        return self.db.collection("users").document(user_id).collection("catches")

    def list(self, user_id):
        docs = self._catches(user_id).order_by("savedAt", direction="DESCENDING").limit(MAX_ENTRIES).stream()
        return [doc.to_dict() for doc in docs]

    def get(self, user_id, entry_id):
        doc = self._catches(user_id).document(entry_id).get()
        return doc.to_dict() if doc.exists else None

    def _count(self, user_id):
        result = self._catches(user_id).count().get()
        return int(result[0][0].value)

    def put(self, user_id, entry):
        ref = self._catches(user_id).document(entry["id"])
        if not ref.get().exists and self._count(user_id) >= MAX_ENTRIES:
            raise LogFull()
        ref.set(entry)

    def put_many(self, user_id, entries):
        existing = {doc.id for doc in self._catches(user_id).select([]).stream()}
        new = [e for e in entries if e["id"] not in existing][: max(0, MAX_ENTRIES - len(existing))]
        for start in range(0, len(new), 400):  # a batch takes at most 500 writes
            batch = self.db.batch()
            for entry in new[start : start + 400]:
                batch.set(self._catches(user_id).document(entry["id"]), entry)
            batch.commit()
        return len(new)

    def delete(self, user_id, entry_id):
        ref = self._catches(user_id).document(entry_id)
        if not ref.get().exists:
            return False
        ref.delete()
        return True

    def delete_all(self, user_id):
        refs = [doc.reference for doc in self._catches(user_id).select([]).stream()]
        for start in range(0, len(refs), 400):
            batch = self.db.batch()
            for ref in refs[start : start + 400]:
                batch.delete(ref)
            batch.commit()
        return len(refs)


_store = None
_store_lock = threading.Lock()


def store():
    """The store, made on first use."""
    global _store
    with _store_lock:
        if _store is None:
            _store = MemoryStore() if CATCH_LOG == "memory" else FirestoreStore()
        return _store
