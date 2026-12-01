"""zero-shot-deploy over HTTP, with a stand-in BioCLIP (tests/helpers.py): no release download, no weights.

The stub always sees one class; the tests check the service's own work through the FastAPI app: the
response shape, the state prior and top_k query parameters, the confidence cutoff, and input validation.
"""

from fastapi.testclient import TestClient
from helpers import fake_classifier, image_bytes
from zero_shot_deploy import create_app


def upload(client, data=None, **params):
    data = image_bytes() if data is None else data
    return client.post("/predict", params=params, files={"file": ("f.jpg", data, "image/jpeg")})


def test_health_reports_the_model():
    body = TestClient(create_app(fake_classifier())).get("/health").json()
    assert body["status"] == "ok"
    assert body["model"] == "release_1/bioclip-2@abcdef0"
    assert body["classes"] == 4
    assert body["device"] == "cpu"
    assert body["confidence_threshold"] == 0.7


def test_predict_names_the_species_with_its_rag_keys():
    response = upload(TestClient(create_app(fake_classifier(seen=0))))
    assert response.status_code == 200
    body = response.json()
    assert body["species"] == "red_drum"
    assert body["common_name"] == "red drum"
    assert body["confirmed"] is True
    assert body["rag_keys"] == ["red_drum", "drums"]
    assert body["state"] is None and body["tier"] is None
    assert len(body["top_k"]) == 3
    assert body["top_k"][0]["species"] == "red_drum"
    assert body["model"] == "release_1/bioclip-2@abcdef0"


def test_predict_with_a_state_and_top_k():
    body = upload(TestClient(create_app(fake_classifier(seen=0))), state="Florida", top_k=2).json()
    assert body["state"] == "Florida" and body["tier"] == "home"
    assert len(body["top_k"]) == 2
    assert all(t["tier"] in ("home", "nearby", "elsewhere") for t in body["top_k"])


def test_below_the_threshold_is_not_confirmed():
    body = upload(TestClient(create_app(fake_classifier(logit_scale=1.0)))).json()  # ~48% < 0.7
    assert body["species"] == "red_drum"
    assert body["confirmed"] is False
    assert body["confidence"] < 0.7


def test_an_unknown_state_is_a_400():
    response = upload(TestClient(create_app(fake_classifier())), state="Atlantis")
    assert response.status_code == 400
    assert "Unknown state 'Atlantis'" in response.json()["detail"]


def test_an_empty_upload_is_a_400():
    response = upload(TestClient(create_app(fake_classifier())), data=b"")
    assert response.status_code == 400
    assert "empty" in response.json()["detail"]


def test_an_unreadable_image_is_a_400():
    response = upload(TestClient(create_app(fake_classifier())), data=b"not an image")
    assert response.status_code == 400
    assert "Could not decode image" in response.json()["detail"]


def test_a_missing_file_is_a_422():
    assert TestClient(create_app(fake_classifier())).post("/predict").status_code == 422
