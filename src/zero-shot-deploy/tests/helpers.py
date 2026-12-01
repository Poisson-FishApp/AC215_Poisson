"""Test helpers: a Classifier with a stand-in BioCLIP, so no release download, no weights, no network.

The fake model "sees" one class: encode_image returns that class's text feature, so the raw similarity is
highest for it and lower for the others by a known margin. The tests then check the service's own work
around the model: the state weighting, the confidence cutoff, the response shape and the HTTP layer.
"""

import io
import math

import torch
from PIL import Image
from zero_shot_deploy import Classifier, split

WEIGHTS = {"home": 1.0, "nearby": 0.5, "elsewhere": 0.2}
THRESHOLD = 0.7

# Four classes: two fish with regulations, one GBIF-only fish (no rag_keys), and non_fish (home everywhere)
CLASSES = [
    {
        "class_key": "red_drum",
        "common_name": "red drum",
        "scientific_name": "Sciaenops ocellatus",
        "rag_keys": "red_drum|drums",
        "home_states": "Florida|Texas",
        "nearby_states": "Georgia",
    },
    {
        "class_key": "striped_bass",
        "common_name": "striped bass",
        "scientific_name": "Morone saxatilis",
        "rag_keys": "striped_bass",
        "home_states": "New York|Massachusetts",
        "nearby_states": "Florida",
    },
    {
        "class_key": "pinfish",
        "common_name": "pinfish",
        "scientific_name": "Lagodon rhomboides",
        "rag_keys": "",
        "home_states": "Florida",
        "nearby_states": "Georgia|Texas",
    },
    {
        "class_key": "non_fish",
        "common_name": "not a fish",
        "scientific_name": "",
        "rag_keys": "",
        "home_states": "Florida|Georgia|Massachusetts|New York|Texas",
        "nearby_states": "",
    },
]


def image_bytes(width=64, height=48, fmt="JPEG", exif=None):
    buffer = io.BytesIO()
    image = Image.new("RGB", (width, height), (0, 120, 200))
    if exif is not None:
        image.save(buffer, fmt, exif=exif)
    else:
        image.save(buffer, fmt)
    return buffer.getvalue()


class FakeModel:
    """encode_image returns `feature` (already a unit vector); logit_scale is BioCLIP's usual 100."""

    def __init__(self, feature, logit_scale=100.0):
        self.feature = feature
        self.logit_scale = torch.tensor(math.log(logit_scale))

    def encode_image(self, image):
        return self.feature.unsqueeze(0).clone()

    # What Classifier.__init__ calls on the real model
    def to(self, device):
        return self

    def eval(self):
        return self


def text_features(n=len(CLASSES)):
    """One orthogonal unit vector per class (the identity), so similarities are 1 for the seen class and 0
    for the others."""
    return torch.eye(n)


def fake_classifier(seen=0, logit_scale=100.0, threshold=THRESHOLD, classes=None, features=None):
    """
    A Classifier that always sees class `seen`. With the default scale 100 the seen class gets
    ~100% confidence; a lower scale spreads the probability (scale 1.0: 4 classes, ~48% / 17% each).
    """
    classes = CLASSES if classes is None else classes
    c = Classifier.__new__(Classifier)  # skip __init__: no download, no open_clip
    c.info = {"release": "release_1", "bioclip": {"revision": "abcdef0123456789"}}
    c.release = "release_1"
    c.model_name = "release_1/bioclip-2@abcdef0"
    c.classes = classes
    c.text_features = text_features(len(classes)) if features is None else features
    c.model = FakeModel(c.text_features[seen], logit_scale)
    c.preprocess = lambda image: torch.zeros(3, 2, 2)  # the fake model ignores the pixels
    c.threshold = threshold
    c.weights = dict(WEIGHTS)
    c.states = sorted({state for cls in classes for state in split(cls["home_states"])})
    c._log_weights = {}
    return c
