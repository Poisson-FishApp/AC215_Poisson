import pytest
import zero_shot_deploy


@pytest.fixture(autouse=True)
def cpu(monkeypatch):
    """The stand-in model's tensors live on the CPU, so the service's must too (a Mac would pick "mps")."""
    monkeypatch.setattr(zero_shot_deploy, "DEVICE", "cpu")
