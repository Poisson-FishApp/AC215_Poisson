"""Species tags are built from --extract-species's mentions only when the chunks are exactly the ones
the mentions were made from: a fingerprint of the chunk texts, not file dates (which `dvc pull` and
copies between machines reset)."""

import json
import os

import pandas as pd
import species_tags
from species_extract import already_extracted, chunks_fingerprint, file_fingerprint

CHUNKS = ["Georgia – Regs\n\nLicenses are required.", "Georgia – Regs\n\nLargemouth bass: 10 per day."]
CONFIG = "test-model|prompt-v1"


def write_chunks(folder, doc, chunks):
    path = os.path.join(folder, f"chunks-{doc}.jsonl")
    pd.DataFrame({"chunk": chunks, "doc": doc, "state": "Georgia", "title": "Regs"}).to_json(
        path, orient="records", lines=True
    )
    return path


def write_mentions(folder, doc, fingerprint=None, config=CONFIG):
    os.makedirs(folder, exist_ok=True)
    result = {
        "doc": doc,
        "state": "Georgia",
        "title": "Regs",
        "extract_config": config,
        "mentions": [{"chunk_index": 1, "name_as_written": "Largemouth Bass", "group_members": []}],
    }
    if fingerprint is not None:
        result["chunks_fingerprint"] = fingerprint
    path = os.path.join(folder, f"mentions-{doc}.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(result, f)
    return path


def setup(tmp_path, fingerprint):
    outputs, mentions = str(tmp_path / "outputs"), str(tmp_path / "species" / "mentions")
    os.makedirs(outputs)
    chunks_path = write_chunks(outputs, "ga", CHUNKS)
    mentions_path = write_mentions(mentions, "ga", fingerprint)
    names = tmp_path / "species_names.csv"
    names.write_text("state,name,class_key\nGeorgia,largemouth bass,largemouth_bass\n", encoding="utf-8")
    return outputs, mentions, str(names), chunks_path, mentions_path


def make_older(path, than):
    """Give path an older modification time than `than`, as after `dvc pull` then --chunk."""
    stat = os.stat(than)
    os.utime(path, (stat.st_atime - 3600, stat.st_mtime - 3600))


def test_fingerprint_depends_on_text_and_order():
    assert chunks_fingerprint(CHUNKS) == chunks_fingerprint(list(CHUNKS))
    assert chunks_fingerprint(CHUNKS) != chunks_fingerprint(CHUNKS[::-1])
    assert chunks_fingerprint(["ab", "c"]) != chunks_fingerprint(["a", "bc"])


def test_tags_from_matching_mentions_even_when_older_than_the_chunks(tmp_path):
    outputs, mentions, names, chunks_path, mentions_path = setup(tmp_path, chunks_fingerprint(CHUNKS))
    make_older(mentions_path, than=chunks_path)  # the date check used to drop these
    assert species_tags.chunk_species(mentions, names, outputs) == {"ga": {1: ["largemouth_bass"]}}


def test_no_tags_when_the_chunks_changed(tmp_path, capsys):
    outputs, mentions, names, _, _ = setup(tmp_path, chunks_fingerprint(CHUNKS))
    write_chunks(outputs, "ga", ["Georgia – Regs\n\nA new first chunk shifts every position."] + CHUNKS)
    assert species_tags.chunk_species(mentions, names, outputs) == {}
    assert "chunks changed since --extract-species" in capsys.readouterr().out


def test_no_tags_from_mentions_without_a_fingerprint(tmp_path, capsys):
    outputs, mentions, names, _, _ = setup(tmp_path, fingerprint=None)
    assert species_tags.chunk_species(mentions, names, outputs) == {}
    assert "predate chunk fingerprints" in capsys.readouterr().out


def test_already_extracted_by_fingerprint_and_config(tmp_path):
    _, _, _, chunks_path, mentions_path = setup(tmp_path, chunks_fingerprint(CHUNKS))
    make_older(mentions_path, than=chunks_path)
    assert already_extracted(mentions_path, chunks_path, CONFIG)
    assert not already_extracted(mentions_path, chunks_path, "other-model|prompt-v2")
    write_chunks(os.path.dirname(chunks_path), "ga", CHUNKS + ["Georgia – Regs\n\nA new last chunk."])
    assert not already_extracted(mentions_path, chunks_path, CONFIG)


def test_old_mentions_newer_than_their_chunks_get_a_fingerprint_without_gemini(tmp_path):
    _, _, _, chunks_path, mentions_path = setup(tmp_path, fingerprint=None)
    make_older(chunks_path, than=mentions_path)  # made after the chunks, as the date check required
    assert already_extracted(mentions_path, chunks_path, CONFIG)
    with open(mentions_path, encoding="utf-8") as f:
        assert json.load(f)["chunks_fingerprint"] == file_fingerprint(chunks_path)


def test_old_mentions_older_than_their_chunks_are_redone(tmp_path):
    _, _, _, chunks_path, mentions_path = setup(tmp_path, fingerprint=None)
    make_older(mentions_path, than=chunks_path)
    assert not already_extracted(mentions_path, chunks_path, CONFIG)
    with open(mentions_path, encoding="utf-8") as f:
        assert "chunks_fingerprint" not in json.load(f)
