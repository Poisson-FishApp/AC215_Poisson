"""Shared fixtures. The boundaries come from tests/fixtures/jurisdictions_small.geojson, a small copy of the
release's jurisdictions.geojson (see fixtures/make_small_jurisdictions.py), so no GCP access is needed;
JURISDICTIONS_FILE points the tests at another file, e.g. zero-shot's geo/jurisdictions.geojson."""

import os

import location_service as ls
import pytest
from fastapi.testclient import TestClient

FIXTURE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "jurisdictions_small.geojson")
GEOJSON = os.environ.get("JURISDICTIONS_FILE") or FIXTURE
# A few classes, as the release's classes.csv has them, for the species list
SPECIES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "classes_small.csv")


@pytest.fixture(scope="session")
def service():
    ls.JURISDICTIONS_FILE = GEOJSON
    ls.SPECIES_FILE = SPECIES
    return ls.LocationService()


@pytest.fixture(scope="session")
def client(service):
    return TestClient(ls.create_app(service))
