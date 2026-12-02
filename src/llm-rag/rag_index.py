"""The ChromaDB index as a file in GCS, for rag-service's embedded mode (Cloud Run, Kubernetes).

`python cli.py --publish-index` builds the index in-process from outputs/embeddings-*.jsonl and
uploads it here; rag-service downloads it at startup when CHROMADB_PATH is set:

    gs://<bucket>/chromadb/index_<timestamp>/index.tar.gz   the index folder (chroma.sqlite3 + vectors)
    gs://<bucket>/chromadb/index_<timestamp>/index.json     what it was built from (see build_metadata)
    gs://<bucket>/chromadb/LATEST                           the newest index's name

The archive also holds the species lists the index was tagged with (species/species.csv and
species_names.csv), so rag-service matches species with the same lists the tags came from: deploying
an index brings its species lists with it.

The same pinned chromadb library (uv.lock) builds and reads the index, and fetch() refuses an index
built by another version or with other embedding settings, instead of failing on a query later.
"""

import json
import os
import re
import shutil
import tarfile
import tempfile
from datetime import UTC, datetime

import chromadb
from rag_config import COLLECTION_NAME, DOCUMENT_TASK_TYPE, EMBEDDING_DIMENSION, EMBEDDING_MODEL

PREFIX = "chromadb"
LATEST = f"{PREFIX}/LATEST"
ARCHIVE = "index.tar.gz"
METADATA = "index.json"
# The species lists packed with the index (see bundle_species)
SPECIES_FOLDER = "species"
# Saved with every embeddings file and every published index: questions must be embedded the same way
EMBEDDING_CONFIG = f"{EMBEDDING_MODEL}|{EMBEDDING_DIMENSION}|{DOCUMENT_TASK_TYPE}"


class IndexMismatch(RuntimeError):
    """The index can't be used by this code: other chromadb version or embedding settings."""


def new_name():
    return datetime.now(UTC).strftime("index_%Y%m%dT%H%M%SZ")


def docs_version(dvc_file="docs.dvc"):
    """A DVC hash (docs.dvc by default), so an index can be traced to the data it came from."""
    if not os.path.exists(dvc_file):
        return ""
    with open(dvc_file, encoding="utf-8") as f:
        match = re.search(r"md5:\s*(\S+)", f.read())
    return match.group(1) if match else ""


def build_metadata(name, chunks, species_tagged_chunks, chunks_by_state=None):
    return {
        "name": name,
        "created": datetime.now(UTC).isoformat(timespec="seconds"),
        "chromadb_version": chromadb.__version__,
        "collection": COLLECTION_NAME,
        "embedding_config": EMBEDDING_CONFIG,
        "chunks": chunks,
        "species_tagged_chunks": species_tagged_chunks,
        # Chunks per state ("Federal" for Title 50), so a refresh can tell when a state's documents vanish
        "chunks_by_state": dict(sorted((chunks_by_state or {}).items())),
        "docs_version": docs_version(),
        "species_version": docs_version("species.dvc"),
    }


def bundle_species(folder, paths):
    """Copy the species lists into the index folder, so they're packed and deployed with the index."""
    target = os.path.join(folder, SPECIES_FOLDER)
    os.makedirs(target, exist_ok=True)
    copied = []
    for path in paths:
        if os.path.exists(path):
            shutil.copy2(path, target)
            copied.append(os.path.basename(path))
    return copied


def bundled_species(folder):
    """The species lists packed with the index in folder ({file name: path}); empty for older indexes."""
    target = os.path.join(folder or "", SPECIES_FOLDER)
    if not folder or not os.path.isdir(target):
        return {}
    return {name: os.path.join(target, name) for name in sorted(os.listdir(target)) if name.endswith(".csv")}


def published_metadata(bucket, name="latest"):
    """index.json of a published index ("latest" or index_<timestamp>), or None if there is none."""
    try:
        name = resolve(bucket, name)
        return json.loads(bucket.blob(f"{PREFIX}/{name}/{METADATA}").download_as_text())
    except FileNotFoundError:
        return None
    except Exception as error:  # google.api_core NotFound, without importing the GCS client here
        if type(error).__name__ == "NotFound":
            return None
        raise


def check(metadata):
    """Raise IndexMismatch unless this code can read the index and query it correctly."""
    problems = []
    if metadata.get("chromadb_version") != chromadb.__version__:
        problems.append(
            f"built with chromadb {metadata.get('chromadb_version')}, this image has {chromadb.__version__}"
        )
    if metadata.get("embedding_config") != EMBEDDING_CONFIG:
        problems.append(f"embedded with {metadata.get('embedding_config')}, rag_config.py says {EMBEDDING_CONFIG}")
    if metadata.get("collection") != COLLECTION_NAME:
        problems.append(f"collection {metadata.get('collection')!r}, expected {COLLECTION_NAME!r}")
    if problems:
        raise IndexMismatch(
            f"Index {metadata.get('name')} can't be used: "
            + "; ".join(problems)
            + ". Republish it with `python cli.py --publish-index`."
        )


def pack(folder, archive_path):
    with tarfile.open(archive_path, "w:gz") as tar:
        tar.add(folder, arcname=".")


def unpack(archive_path, folder):
    os.makedirs(folder, exist_ok=True)
    with tarfile.open(archive_path, "r:gz") as tar:
        # "data" refuses absolute paths, links and anything that would land outside folder
        tar.extractall(folder, filter="data")


def publish(bucket, folder, metadata):
    """Upload the index folder and its metadata, then point LATEST at it. Returns the gs:// prefix."""
    name = metadata["name"]
    with tempfile.TemporaryDirectory() as tmp:
        archive = os.path.join(tmp, ARCHIVE)
        pack(folder, archive)
        bucket.blob(f"{PREFIX}/{name}/{ARCHIVE}").upload_from_filename(archive)
    bucket.blob(f"{PREFIX}/{name}/{METADATA}").upload_from_string(
        json.dumps(metadata, indent=2), content_type="application/json"
    )
    # Last, so rag-service never sees a LATEST whose files aren't all uploaded yet
    bucket.blob(LATEST).upload_from_string(name, content_type="text/plain")
    return f"gs://{bucket.name}/{PREFIX}/{name}/"


def resolve(bucket, name):
    """ "latest" -> the name in LATEST; any other name is used as given."""
    if name != "latest":
        return name
    blob = bucket.blob(LATEST)
    if not blob.exists():
        raise FileNotFoundError(
            f"No gs://{bucket.name}/{LATEST}: publish an index with `python cli.py --publish-index`"
        )
    return blob.download_as_text().strip()


def local_metadata(folder):
    path = os.path.join(folder, METADATA)
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def fetch(bucket, name, folder):
    """Make folder hold the index `name` ("latest" or index_<timestamp>) and return its metadata.

    An index already in folder (from an earlier start, or mounted) is kept if it's the one asked
    for; folder is replaced otherwise. Raises IndexMismatch for an index this code can't use."""
    name = resolve(bucket, name)
    existing = local_metadata(folder)
    if existing and existing.get("name") == name and os.path.exists(os.path.join(folder, "chroma.sqlite3")):
        check(existing)
        return existing

    metadata = json.loads(bucket.blob(f"{PREFIX}/{name}/{METADATA}").download_as_text())
    check(metadata)  # before downloading the large file
    if os.path.exists(folder):
        shutil.rmtree(folder)
    with tempfile.TemporaryDirectory() as tmp:
        archive = os.path.join(tmp, ARCHIVE)
        bucket.blob(f"{PREFIX}/{name}/{ARCHIVE}").download_to_filename(archive)
        unpack(archive, folder)
    with open(os.path.join(folder, METADATA), "w", encoding="utf-8") as f:
        json.dump(metadata, f, indent=2)
    return metadata
