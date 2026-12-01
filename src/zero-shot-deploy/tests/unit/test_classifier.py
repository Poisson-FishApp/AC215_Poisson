"""The classifier on its own (no HTTP): the state tiers and their weights, the confidence cutoff, the
response shape, decoding, and where the release and weights come from. BioCLIP is stubbed (tests/helpers.py)."""

import csv
import json
import math
import os

import pytest
import torch
import zero_shot_deploy
from helpers import CLASSES, WEIGHTS, FakeModel, fake_classifier, image_bytes
from PIL import Image
from zero_shot_deploy import Classifier, decode, split

# -- split ------------------------------------------------


def test_split_separates_on_bars_and_drops_blanks():
    assert split("red_drum|drums") == ["red_drum", "drums"]
    assert split("") == []
    assert split("a||b|") == ["a", "b"]


# -- tiers and weights ------------------------------------


def test_tiers_home_nearby_elsewhere():
    c = fake_classifier()
    assert c.tiers("Florida") == ["home", "nearby", "home", "home"]
    assert c.tiers("Georgia") == ["nearby", "elsewhere", "nearby", "home"]
    assert c.tiers("New York") == ["elsewhere", "home", "elsewhere", "home"]


def test_non_fish_is_home_everywhere():
    c = fake_classifier()
    assert all(c.tiers(state)[-1] == "home" for state in c.states)


def test_unknown_state_is_refused():
    with pytest.raises(ValueError, match="Unknown state 'Ohio'"):
        fake_classifier().tiers("Ohio")
    with pytest.raises(ValueError, match="full name"):
        fake_classifier().tiers("florida")  # full names, as written in classes.csv


def test_log_weights_are_the_logs_of_the_tier_weights_and_cached():
    c = fake_classifier()
    weights = c.log_weights("Georgia")
    expected = [math.log(WEIGHTS[t]) for t in ("nearby", "elsewhere", "nearby", "home")]
    assert weights.tolist() == pytest.approx(expected)
    assert c.log_weights("Georgia") is weights  # computed once per state


# -- predict ----------------------------------------------


def test_predict_names_the_class_the_model_sees():
    result = fake_classifier(seen=1).predict(image_bytes())
    assert result["species"] == "striped_bass"
    assert result["common_name"] == "striped bass"
    assert result["scientific_name"] == "Morone saxatilis"
    assert result["confidence"] == pytest.approx(1.0, abs=1e-6)
    assert result["model"] == "release_1/bioclip-2@abcdef0"
    assert result["state"] is None and result["tier"] is None


def test_confidences_are_a_softmax_over_the_classes():
    # scale 1, one class at similarity 1 and three at 0: e / (e + 3) and 1 / (e + 3)
    result = fake_classifier(logit_scale=1.0).predict(image_bytes(), top_k=4)
    probs = [c["confidence"] for c in result["top_k"]]
    assert probs[0] == pytest.approx(math.e / (math.e + 3))
    assert probs[1:] == pytest.approx([1 / (math.e + 3)] * 3)
    assert sum(probs) == pytest.approx(1.0)


def test_top_k_is_sorted_and_capped_at_the_number_of_classes():
    c = fake_classifier(logit_scale=1.0)
    assert len(c.predict(image_bytes())["top_k"]) == 3  # the default
    top = c.predict(image_bytes(), top_k=10)["top_k"]
    assert len(top) == len(CLASSES)
    assert [t["confidence"] for t in top] == sorted((t["confidence"] for t in top), reverse=True)
    assert top[0]["species"] == "red_drum"


def test_confirmed_only_at_or_above_the_threshold():
    assert fake_classifier(logit_scale=100.0).predict(image_bytes())["confirmed"]  # ~100%
    assert not fake_classifier(logit_scale=1.0).predict(image_bytes())["confirmed"]  # ~48% < 0.7
    assert fake_classifier(logit_scale=1.0, threshold=0.4).predict(image_bytes())["confirmed"]


def test_non_fish_is_never_confirmed():
    result = fake_classifier(seen=3).predict(image_bytes())
    assert result["species"] == "non_fish" and result["confidence"] > 0.99
    assert not result["confirmed"]
    assert result["rag_keys"] == []


def test_rag_keys_are_the_class_and_its_groups():
    assert fake_classifier(seen=0).predict(image_bytes())["rag_keys"] == ["red_drum", "drums"]
    assert fake_classifier(seen=2).predict(image_bytes())["rag_keys"] == []  # pinfish: no regulation


def graded_features():
    """Text features where the image matches red_drum best (1.0), then striped_bass (0.9), pinfish (0.5),
    non_fish (0): a ranking the state prior can reorder, with no ties."""
    f = torch.zeros(4, 4)
    f[0, 0], f[1, 0], f[2, 0], f[3, 0] = 1.0, 0.9, 0.5, 0.0
    return f


def test_state_weighting_multiplies_probabilities_by_the_tier_weight():
    c = fake_classifier(seen=0, logit_scale=5.0, features=graded_features())
    plain = {t["species"]: t["confidence"] for t in c.predict(image_bytes(), top_k=4)["top_k"]}
    weighted = {t["species"]: t["confidence"] for t in c.predict(image_bytes(), top_k=4, state="Georgia")["top_k"]}
    tiers = dict(zip([cls["class_key"] for cls in CLASSES], c.tiers("Georgia")))
    scaled = {k: p * WEIGHTS[tiers[k]] for k, p in plain.items()}
    total = sum(scaled.values())
    for k in plain:
        assert weighted[k] == pytest.approx(scaled[k] / total, rel=1e-5)


def test_the_state_can_change_the_answer():
    c = fake_classifier(seen=0, logit_scale=5.0, features=graded_features())
    assert c.predict(image_bytes())["species"] == "red_drum"  # no state: the best match wins
    florida = c.predict(image_bytes(), state="Florida")
    assert florida["species"] == "red_drum" and florida["tier"] == "home"
    new_york = c.predict(image_bytes(), state="New York")  # red drum is elsewhere (x0.2), striped bass home
    assert new_york["species"] == "striped_bass" and new_york["tier"] == "home"
    assert new_york["state"] == "New York"
    assert [t["species"] for t in new_york["top_k"]] == ["striped_bass", "red_drum", "pinfish"]
    assert [t["tier"] for t in new_york["top_k"]] == ["home", "elsewhere", "elsewhere"]


def test_predict_with_an_unknown_state_is_refused_before_the_model_runs():
    with pytest.raises(ValueError, match="Unknown state"):
        fake_classifier().predict(image_bytes(), state="Atlantis")


# -- decode -----------------------------------------------


def test_decode_gives_an_rgb_image():
    image = decode(image_bytes(30, 20))
    assert image.mode == "RGB" and image.size == (30, 20)


def test_decode_converts_png_with_alpha_to_rgb():
    import io

    buffer = io.BytesIO()
    Image.new("RGBA", (10, 10), (0, 0, 0, 0)).save(buffer, "PNG")
    assert decode(buffer.getvalue()).mode == "RGB"


def test_decode_applies_the_exif_rotation():
    exif = Image.Exif()
    exif[0x0112] = 6  # orientation 6: the phone was held upright, the pixels are stored rotated 90°
    image = decode(image_bytes(64, 48, exif=exif))
    assert image.size == (48, 64)


def test_decode_refuses_non_images():
    with pytest.raises(ValueError, match="Could not decode image"):
        decode(b"not an image")


# -- the release and the weights --------------------------


class FakeBlob:
    def __init__(self, store, name):
        self.store, self.name = store, name

    def download_to_filename(self, path, timeout=None):
        if self.name not in self.store.files:
            raise FileNotFoundError(self.name)
        with open(path, "wb") as f:
            f.write(self.store.files[self.name])
        self.store.downloads.append(self.name)


class FakeBucket:
    """gs://<BUCKET>/ as a dict of blob name -> bytes; records what was downloaded and listed."""

    def __init__(self, files):
        self.files, self.downloads, self.listings = files, [], 0

    def list_blobs(self, prefix):
        self.listings += 1
        return [FakeBlob(self, name) for name in sorted(self.files) if name.startswith(prefix)]

    def blob(self, name):
        return FakeBlob(self, name)


def release_files(release="release_2", revision="abcdef0123456789"):
    info = {
        "release": release,
        "bioclip": {"revision": revision, "gcs_prefix": f"models/bioclip-2/{revision}"},
        "weights": WEIGHTS,
        "confidence_threshold": 0.7,
    }
    files = {
        f"models/zero-shot/{release}/classes.csv": b"class_key\n",
        f"models/zero-shot/{release}/text_features.pt": b"pt",
        f"models/zero-shot/{release}/release.json": json.dumps(info).encode(),
        f"models/bioclip-2/{revision}/open_clip_config.json": b"{}",
        f"models/bioclip-2/{revision}/open_clip_model.safetensors": b"weights",
    }
    return files, info


@pytest.fixture
def bucket(monkeypatch, tmp_path):
    files, _ = release_files()
    bucket = FakeBucket(files)
    monkeypatch.setattr(zero_shot_deploy, "_bucket", bucket)
    monkeypatch.setattr(zero_shot_deploy, "MODEL_DIR", str(tmp_path))
    return bucket


def test_latest_release_is_the_newest_complete_one(bucket):
    bucket.files["models/zero-shot/release_1/release.json"] = b"{}"
    bucket.files["models/zero-shot/release_3/classes.csv"] = b""  # still uploading: no release.json yet
    bucket.files["models/zero-shot/release_notes.txt"] = b""  # not a release folder
    assert zero_shot_deploy._find_latest_release() == "release_2"


def test_no_release_is_an_error(bucket):
    bucket.files.clear()
    with pytest.raises(FileNotFoundError, match="No release"):
        zero_shot_deploy._find_latest_release()


def test_download_skips_files_already_cached(bucket, tmp_path):
    local = tmp_path / "r"
    local.mkdir()
    (local / "classes.csv").write_bytes(b"cached")
    zero_shot_deploy._download("models/zero-shot/release_2", ["classes.csv", "release.json"], str(local))
    assert bucket.downloads == ["models/zero-shot/release_2/release.json"]
    assert (local / "classes.csv").read_bytes() == b"cached"
    assert (local / "release.json").exists() and not (local / "release.json.part").exists()


def test_download_model_pulls_the_release_and_the_weights_it_names(bucket, monkeypatch, tmp_path):
    monkeypatch.setattr(zero_shot_deploy, "MODEL_RELEASE", "latest")
    release_dir, weights_dir, info = zero_shot_deploy.download_model()
    assert release_dir == str(tmp_path / "releases" / "release_2")
    assert weights_dir == str(tmp_path / "bioclip-2" / "abcdef0123456789")
    assert info["release"] == "release_2" and info["confidence_threshold"] == 0.7
    assert sorted(os.listdir(release_dir)) == ["classes.csv", "release.json", "text_features.pt"]
    assert sorted(os.listdir(weights_dir)) == ["open_clip_config.json", "open_clip_model.safetensors"]
    assert len(bucket.downloads) == 5


def test_a_pinned_release_never_lists_the_bucket(bucket, monkeypatch):
    monkeypatch.setattr(zero_shot_deploy, "MODEL_RELEASE", "release_2")
    _, _, info = zero_shot_deploy.download_model()
    assert info["release"] == "release_2"
    assert bucket.listings == 0


# -- Classifier.__init__ ----------------------------------


def write_release(tmp_path, classes=CLASSES, rows=None):
    release_dir, weights_dir = tmp_path / "release", tmp_path / "weights"
    release_dir.mkdir()
    weights_dir.mkdir()
    with open(release_dir / "classes.csv", "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(classes[0]))
        writer.writeheader()
        writer.writerows(classes)
    torch.save(torch.eye(len(classes) if rows is None else rows), release_dir / "text_features.pt")
    info = {
        "release": "release_9",
        "bioclip": {"revision": "0123456789abcdef", "gcs_prefix": "models/bioclip-2/0123456789abcdef"},
        "weights": WEIGHTS,
        "confidence_threshold": 0.7,
    }
    return str(release_dir), str(weights_dir), info


@pytest.fixture
def local_model(monkeypatch, tmp_path):
    """A release on disk and a stand-in open_clip, so Classifier() needs neither GCS nor BioCLIP."""
    loaded = {}

    def create_model_and_transforms(name):
        loaded["name"] = name
        return FakeModel(torch.eye(4)[0]), None, (lambda image: torch.zeros(3, 2, 2))

    monkeypatch.setattr(zero_shot_deploy.open_clip, "create_model_and_transforms", create_model_and_transforms)
    monkeypatch.setattr(zero_shot_deploy, "CONFIDENCE_THRESHOLD", None)

    def use(**kwargs):
        release = write_release(tmp_path, **kwargs)
        monkeypatch.setattr(zero_shot_deploy, "download_model", lambda: release)
        return release

    use.loaded = loaded
    return use


def test_classifier_loads_the_release(local_model):
    _, weights_dir, _ = local_model()
    c = Classifier()
    assert local_model.loaded["name"] == f"local-dir:{weights_dir}"
    assert c.model_name == "release_9/bioclip-2@0123456"
    assert [cls["class_key"] for cls in c.classes] == ["red_drum", "striped_bass", "pinfish", "non_fish"]
    assert c.text_features.shape == (4, 4)
    assert c.threshold == 0.7 and c.weights == WEIGHTS
    assert c.states == ["Florida", "Georgia", "Massachusetts", "New York", "Texas"]
    assert c.predict(image_bytes())["species"] == "red_drum"  # the whole thing works end to end


def test_the_threshold_can_be_overridden(local_model, monkeypatch):
    local_model()
    monkeypatch.setattr(zero_shot_deploy, "CONFIDENCE_THRESHOLD", "0.55")
    assert Classifier().threshold == 0.55


def test_a_release_whose_features_do_not_match_its_classes_is_refused(local_model):
    local_model(rows=3)
    with pytest.raises(ValueError, match="3 rows but classes.csv has 4 classes"):
        Classifier()
