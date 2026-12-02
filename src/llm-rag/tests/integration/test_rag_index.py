"""rag_index.py (publishing and fetching the index for embedded mode) and chat.py's embedded client,
with a real ChromaDB in a temporary folder and an in-memory stand-in for the GCS bucket."""

import json
import os

os.environ.setdefault("GCP_PROJECT", "test-project")  # chat.py reads it at import

import chat
import chromadb
import pytest
import rag_index
import rag_service


class FakeBlob:
    def __init__(self, bucket, name):
        self.bucket, self.name = bucket, name

    def exists(self):
        return self.name in self.bucket.files

    def upload_from_filename(self, path):
        self.bucket.files[self.name] = open(path, "rb").read()

    def upload_from_string(self, text, content_type=None):
        self.bucket.files[self.name] = text.encode()

    def download_as_text(self):
        if self.name not in self.bucket.files:
            raise FileNotFoundError(self.name)
        return self.bucket.files[self.name].decode()

    def download_to_filename(self, path):
        self.bucket.downloads.append(self.name)
        with open(path, "wb") as f:
            f.write(self.bucket.files[self.name])


class FakeBucket:
    name = "test-bucket"

    def __init__(self):
        self.files, self.downloads = {}, []

    def blob(self, name):
        return FakeBlob(self, name)


@pytest.fixture(autouse=True)
def fresh_chroma():
    """Each test opens its own folders; ChromaDB caches clients per path, so start clean."""
    chromadb.api.client.SharedSystemClient.clear_system_cache()
    yield
    chat._embedded_client = None
    chromadb.api.client.SharedSystemClient.clear_system_cache()


def build_index(folder, name="index_test"):
    """A tiny index like --publish-index's: two chunks with metadata, plus its index.json."""
    client = chat.embedded_client(folder)
    collection = client.create_collection(name=chat.COLLECTION_NAME, metadata={"hnsw:space": "cosine"})
    collection.add(
        ids=["fl-1", "ga-1"],
        documents=["Dolphin: 10 per person.", "Bass: 10 per day."],
        metadatas=[{"state": "Florida", "sp_dolphin": True}, {"state": "Georgia"}],
        embeddings=[[1.0, 0.0, 0.0], [0.0, 1.0, 0.0]],
    )
    chromadb.api.client.SharedSystemClient.clear_system_cache()
    metadata = rag_index.build_metadata(name, chunks=2, species_tagged_chunks=1)
    with open(os.path.join(folder, rag_index.METADATA), "w", encoding="utf-8") as f:
        json.dump(metadata, f)
    return metadata


def test_metadata_records_versions():
    metadata = rag_index.build_metadata("index_x", chunks=5, species_tagged_chunks=2)
    assert metadata["chromadb_version"] == chromadb.__version__
    assert metadata["embedding_config"] == rag_index.EMBEDDING_CONFIG
    assert metadata["chunks_by_state"] == {}
    rag_index.check(metadata)  # this code can use what it just built


def test_metadata_records_states_and_both_data_versions(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "docs.dvc").write_text("outs:\n- md5: aaa.dir\n  path: docs\n")
    (tmp_path / "species.dvc").write_text("outs:\n- md5: bbb.dir\n  path: species\n")
    metadata = rag_index.build_metadata("index_x", 3, 1, {"Georgia": 1, "Federal": 2})
    assert metadata["chunks_by_state"] == {"Federal": 2, "Georgia": 1}
    assert (metadata["docs_version"], metadata["species_version"]) == ("aaa.dir", "bbb.dir")


def test_species_lists_travel_with_the_published_index(tmp_path):
    source, target = str(tmp_path / "built"), str(tmp_path / "served")
    metadata = build_index(source)
    species = tmp_path / "species.csv"
    species.write_text("class_key\ndolphin\n")
    assert rag_index.bundle_species(source, [str(species), str(tmp_path / "missing.csv")]) == ["species.csv"]

    bucket = FakeBucket()
    rag_index.publish(bucket, source, metadata)
    rag_index.fetch(bucket, "latest", target)
    bundled = rag_index.bundled_species(target)
    assert list(bundled) == ["species.csv"] and open(bundled["species.csv"]).read() == "class_key\ndolphin\n"
    assert rag_index.bundled_species(None) == {} and rag_index.bundled_species(str(tmp_path / "none")) == {}


def test_published_metadata_reads_latest_or_returns_none(tmp_path):
    bucket = FakeBucket()
    assert rag_index.published_metadata(bucket) is None
    source = str(tmp_path / "built")
    rag_index.publish(bucket, source, build_index(source))
    assert rag_index.published_metadata(bucket)["name"] == "index_test"
    assert rag_index.published_metadata(bucket, "index_gone") is None


@pytest.mark.parametrize(
    "field,value,message",
    [
        ("chromadb_version", "9.9.9", "chromadb 9.9.9"),
        ("embedding_config", "other-model|768|RETRIEVAL_DOCUMENT", "other-model"),
        ("collection", "old-collection", "old-collection"),
    ],
)
def test_check_refuses_an_index_this_code_cant_use(field, value, message):
    metadata = {**rag_index.build_metadata("index_x", 1, 0), field: value}
    with pytest.raises(rag_index.IndexMismatch, match=message):
        rag_index.check(metadata)


def test_publish_then_fetch_latest_and_query_embedded(tmp_path, monkeypatch):
    source, target = str(tmp_path / "built"), str(tmp_path / "served")
    metadata = build_index(source)
    bucket = FakeBucket()

    assert rag_index.publish(bucket, source, metadata) == "gs://test-bucket/chromadb/index_test/"
    assert bucket.files["chromadb/LATEST"] == b"index_test"

    fetched = rag_index.fetch(bucket, "latest", target)
    assert fetched["name"] == "index_test" and os.path.exists(os.path.join(target, "chroma.sqlite3"))

    # chat.get_collection() opens it in-process when CHROMADB_PATH is set
    monkeypatch.setattr(chat, "CHROMADB_PATH", target)
    collection = chat.get_collection()
    assert collection.count() == 2
    found = collection.query(query_embeddings=[[0.9, 0.1, 0.0]], n_results=1, where={"sp_dolphin": True})
    assert found["ids"][0] == ["fl-1"]
    assert chat.get_collection() is not None and chat._embedded_client is not None  # opened once, reused


def test_fetch_keeps_an_index_already_there(tmp_path):
    source, target = str(tmp_path / "built"), str(tmp_path / "served")
    bucket = FakeBucket()
    rag_index.publish(bucket, source, build_index(source))
    rag_index.fetch(bucket, "index_test", target)
    rag_index.fetch(bucket, "index_test", target)  # e.g. a restart with the folder still there
    assert bucket.downloads == ["chromadb/index_test/index.tar.gz"]


def test_fetch_refuses_a_mismatched_index_before_downloading_it(tmp_path):
    source = str(tmp_path / "built")
    bucket = FakeBucket()
    rag_index.publish(bucket, source, {**build_index(source), "chromadb_version": "0.0.1"})
    with pytest.raises(rag_index.IndexMismatch):
        rag_index.fetch(bucket, "latest", str(tmp_path / "served"))
    assert bucket.downloads == []


def test_latest_without_any_published_index(tmp_path):
    with pytest.raises(FileNotFoundError, match="--publish-index"):
        rag_index.fetch(FakeBucket(), "latest", str(tmp_path / "served"))


def test_unpack_refuses_paths_outside_the_folder(tmp_path):
    import io
    import tarfile

    archive = tmp_path / "evil.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        info = tarfile.TarInfo("../escaped.txt")
        info.size = 3
        tar.addfile(info, io.BytesIO(b"bad"))
    with pytest.raises(tarfile.TarError):
        rag_index.unpack(str(archive), str(tmp_path / "out"))
    assert not (tmp_path / "escaped.txt").exists()


# --- rag_service.prepare_index ---


def test_prepare_index_uses_the_server_without_chromadb_path(monkeypatch):
    monkeypatch.setattr(rag_service, "CHROMADB_PATH", None)
    assert rag_service.prepare_index() is None


def test_prepare_index_uses_a_local_index_without_a_bucket(tmp_path, monkeypatch):
    folder = str(tmp_path / "served")
    build_index(folder)
    monkeypatch.setattr(rag_service, "CHROMADB_PATH", folder)
    monkeypatch.setattr(rag_service, "GCS_BUCKET_NAME", None)
    assert rag_service.prepare_index()["name"] == "index_test"


def test_species_lists_come_from_the_embedded_index(tmp_path, monkeypatch):
    index_folder = tmp_path / "served"
    (index_folder / "species").mkdir(parents=True)
    for name in ("species.csv", "species_names.csv"):
        (index_folder / "species" / name).write_text(f"{name}\n")
    monkeypatch.chdir(tmp_path)  # species/ is relative to the working directory
    monkeypatch.setattr(rag_service, "GCS_BUCKET_NAME", "must-not-be-used")
    rag_service.download_species_files(str(index_folder))
    assert open(chat.SPECIES_CSV).read() == "species.csv\n"
    assert open(chat.SPECIES_NAMES_CSV).read() == "species_names.csv\n"


def test_species_lists_already_there_are_kept(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    os.makedirs("species")
    for path in (chat.SPECIES_CSV, chat.SPECIES_NAMES_CSV):
        with open(path, "w") as f:
            f.write("local\n")
    rag_service.download_species_files(str(tmp_path / "no-index"))
    assert open(chat.SPECIES_CSV).read() == "local\n"


def test_prepare_index_fails_startup_on_a_mismatch(tmp_path, monkeypatch):
    folder = str(tmp_path / "served")
    build_index(folder)
    with open(os.path.join(folder, rag_index.METADATA), "w", encoding="utf-8") as f:
        json.dump({**rag_index.build_metadata("index_test", 2, 1), "chromadb_version": "0.0.1"}, f)
    monkeypatch.setattr(rag_service, "CHROMADB_PATH", folder)
    monkeypatch.setattr(rag_service, "GCS_BUCKET_NAME", None)
    with pytest.raises(rag_index.IndexMismatch):
        rag_service.prepare_index()
