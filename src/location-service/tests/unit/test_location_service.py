"""LocationService on its own: points, photos' EXIF, the device's GPS and manual choices -> jurisdiction and
catch date. Uses tests/fixtures/jurisdictions_small.geojson (see tests/conftest.py)."""

import location_service as ls
import pytest
from fastapi.testclient import TestClient
from helpers import photo

# Known points, as in zero-shot's jurisdictions.py
KNOWN = [
    ("Tampa", 27.95, -82.46, "Florida"),
    ("Off Clearwater, 5 nm (inside Gulf Florida's 9 nm)", 27.98, -82.93, "Florida"),
    ("Off Clearwater, 40 nm", 27.98, -83.60, "Federal - Gulf"),
    ("Gulf Stream off Jupiter, 15 nm", 26.95, -79.78, "Federal - South Atlantic"),
    ("Off Jacksonville, 20 nm", 30.33, -81.00, "Federal - South Atlantic"),
    ("Off Savannah, 30 nm", 31.80, -80.40, "Federal - South Atlantic"),
    ("Florida Straits south of Key West", 24.30, -81.80, "Federal - South Atlantic"),
    ("Off Dry Tortugas, west of 83 W", 24.60, -83.20, "Federal - Gulf"),
    ("Off Galveston, 5 nm (inside Texas' 9 nm)", 29.22, -94.72, "Texas"),
    ("Off Galveston, 30 nm", 28.85, -94.40, "Federal - Gulf"),
    ("Off Oregon Inlet NC, 30 nm", 35.80, -75.00, "Federal - South Atlantic"),
    ("Off Virginia Beach, 30 nm", 36.85, -75.40, "Federal - Mid-Atlantic"),
    ("Georges Bank", 41.40, -67.80, "Federal - New England"),
    ("Lake Erie off Erie PA", 42.25, -80.10, "Pennsylvania"),
    ("Lake Michigan off Chicago", 41.95, -87.50, "Illinois"),
    ("Lake Ontario, Canadian side", 43.50, -79.30, "none"),
    ("Toronto", 43.65, -79.38, "none"),
    ("Off Kona, 30 nm", 19.60, -156.60, "Federal - Western Pacific"),
    ("Kenai River AK", 60.55, -151.25, "Alaska"),
    ("Bering Sea, 100 nm", 58.00, -168.00, "Federal - North Pacific"),
    ("Off Monterey, 20 nm", 36.75, -122.30, "Federal - Pacific"),
    ("Bahamas", 25.05, -77.35, "none"),
    ("Off Puerto Rico", 18.60, -66.50, "none"),
]


@pytest.mark.parametrize("name,lat,lon,expected", KNOWN, ids=[k[0] for k in KNOWN])
def test_known_points(service, name, lat, lon, expected):
    assert service.locator.locate(lat, lon)["jurisdiction"] == expected


# -- photos ---------------------------------------------------------------------
def test_photo_gps_needs_no_confirmation(service):
    ctx = service.from_photo(photo(27.98, -83.60, "2026:11:08 07:15:00", "-05:00"))
    assert ctx.found and ctx.source == "photo" and not ctx.needs_confirmation
    assert (ctx.jurisdiction, ctx.kind, ctx.nearest_state) == ("Federal - Gulf", "federal", "Florida")
    assert ctx.label == "Federal waters (Gulf), off Florida"
    assert (ctx.latitude, ctx.longitude) == (27.98, -83.6)  # rounded to ~1 km
    assert ctx.photo_taken_at == "2026-11-08T07:15:00-05:00"
    assert (ctx.catch_date, ctx.date_source) == ("2026-11-08", "photo")


def test_photo_heic(service):
    pytest.importorskip("pillow_heif")
    ctx = service.from_photo(photo(19.60, -156.60, "2026:06:01 10:00:00", fmt="HEIF"))
    assert ctx.found and ctx.jurisdiction == "Federal - Western Pacific" and ctx.nearest_state == "Hawaii"


def test_photo_eastern_longitude_aleutians(service):
    ctx = service.from_photo(photo(52.93, 173.20))  # Attu Island, east of 180
    assert ctx.jurisdiction == "Alaska"


def test_photo_southern_hemisphere_is_outside(service):
    ctx = service.from_photo(photo(-33.86, 151.21))  # Sydney
    assert ctx.found and ctx.kind == "none" and ctx.label == ls.OUTSIDE


def test_photo_rounding_keeps_sign(service):
    # Rounded to 4 decimals (~10 m): a fishing spot for the catch log, no finer
    ctx = service.from_photo(photo(-33.868812, 151.209296))
    assert (ctx.latitude, ctx.longitude) == (-33.8688, 151.2093)


def test_photo_without_gps_keeps_its_date(service):
    ctx = service.from_photo(photo(taken="2025:01:21 22:05:29", offset="-06:00"), client_date="2026-11-09")
    assert not ctx.found and ctx.needs_confirmation and ctx.jurisdiction is None
    assert (ctx.catch_date, ctx.date_source, ctx.photo_age_days) == ("2025-01-21", "photo", 657)


def test_photo_without_gps_or_date_uses_client_date(service):
    ctx = service.from_photo(photo(), client_date="2026-07-04")
    assert not ctx.found and (ctx.catch_date, ctx.date_source) == ("2026-07-04", "client")


def test_photo_blank_gps_fix_is_ignored(service):
    assert not service.from_photo(photo(0.0, 0.0)).found


def test_photo_gps_error_sets_alternatives(service):
    # Just inside Florida's 9 nm line off Clearwater, with a 3 km GPS error: federal waters are within reach
    lon = -82.85
    while service.locator.locate(27.98, lon)["kind"] == "state":
        lon -= 0.005
    ctx = service.from_photo(photo(27.98, lon + 0.01, error=3000))
    assert ctx.jurisdiction == "Florida" and ctx.accuracy_m == 3000 and ctx.alternatives == ["Federal - Gulf"]


def test_not_an_image(service):
    with pytest.raises(ValueError):
        service.from_photo(b"not an image")


# -- device GPS and manual choices --------------------------------------------------
def test_device_gps_needs_confirmation(service):
    ctx = service.from_request(
        ls.LocateRequest(latitude=29.22, longitude=-94.72, accuracy_m=20, client_date="2026-11-09")
    )
    assert ctx.jurisdiction == "Texas" and ctx.source == "device" and ctx.needs_confirmation
    assert (ctx.catch_date, ctx.date_source) == ("2026-11-09", "client")


def test_device_gps_with_photo_date(service):
    ctx = service.from_request(
        ls.LocateRequest(
            latitude=29.22, longitude=-94.72, client_date="2026-11-09", photo_taken_at="2026-11-07T18:00:00"
        )
    )
    assert (ctx.catch_date, ctx.date_source, ctx.photo_age_days) == ("2026-11-07", "photo", 2)


def test_manual_date_overrides(service):
    ctx = service.from_request(
        ls.LocateRequest(
            jurisdiction="Maine",
            catch_date="2026-05-01",
            photo_taken_at="2026-11-07T18:00:00",
            client_date="2026-11-09",
        )
    )
    assert (ctx.catch_date, ctx.date_source) == ("2026-05-01", "manual")


def test_manual_choices(service):
    state = service.from_request(ls.LocateRequest(jurisdiction="Florida"))
    assert (state.kind, state.nearest_state, state.source, state.needs_confirmation) == (
        "state",
        "Florida",
        "manual",
        False,
    )
    federal = service.from_request(ls.LocateRequest(jurisdiction="Federal - Gulf", nearest_state="Texas"))
    assert (federal.kind, federal.nearest_state, federal.label) == (
        "federal",
        "Texas",
        "Federal waters (Gulf), off Texas",
    )
    outside = service.from_request(ls.LocateRequest(jurisdiction=ls.OUTSIDE))
    assert (outside.jurisdiction, outside.kind) == ("none", "none")


def test_manual_unknown(service):
    with pytest.raises(ValueError):
        service.from_request(ls.LocateRequest(jurisdiction="Atlantis"))
    with pytest.raises(ValueError):
        service.from_request(ls.LocateRequest(jurisdiction="Federal - Gulf", nearest_state="Atlantis"))


@pytest.mark.parametrize(
    "body",
    [
        {"latitude": 95, "longitude": -80},  # impossible latitude
        {"latitude": 27, "longitude": 200},  # impossible longitude
        {"latitude": 27},  # half a position
        {},  # nothing
        {"latitude": 27, "longitude": -80, "jurisdiction": "Florida"},  # both
    ],
)
def test_bad_requests(body):
    with pytest.raises(ValueError):
        ls.LocateRequest(**body)


# -- the species around a place (the explore map) ---------


def test_species_regulated_first_then_by_name(service):
    found = service.species("Florida")
    names = [(s["common_name"] or s["scientific_name"]) for s in found["home"]]
    assert names == ["blue crab", "red drum", "pinfish", "Procambarus clarkii"]
    assert [s["regulated"] for s in found["home"]] == [True, True, False, False]


def test_species_nearby_leaves_out_the_home_ones(service):
    found = service.species("Georgia")
    assert found["home"] == []
    assert [s["species"] for s in found["nearby"]] == ["red_drum", "pinfish"]


def test_species_in_federal_waters(service):
    found = service.species("Federal - Gulf")
    assert found["label"] == "Federal waters (Gulf)"
    assert [s["species"] for s in found["home"]] == ["red_drum", "pinfish"]


def test_species_never_lists_non_fish(service):
    for place in ("Florida", "Massachusetts", "Texas"):
        assert all(s["species"] != "non_fish" for s in service.species(place)["home"])


def test_species_outside_us_waters_is_empty(service):
    for name in (ls.OUTSIDE, "none"):
        assert service.species(name) == {"jurisdiction": "none", "label": ls.OUTSIDE, "home": [], "nearby": []}


def test_species_unknown_place(service):
    with pytest.raises(ValueError, match="Unknown jurisdiction"):
        service.species("Atlantis")


def test_species_a_known_place_with_none_recorded(service):
    assert service.species("Ohio")["home"] == []


def test_species_list_is_optional(monkeypatch):
    """No classes.csv (an older release): everything else works, and /species says it's unavailable."""
    monkeypatch.setattr(ls, "SPECIES_FILE", None)
    service = ls.LocationService()
    assert service.species_index is None
    with pytest.raises(LookupError):
        service.species("Florida")
    client = TestClient(ls.create_app(service))
    assert client.get("/species", params={"jurisdiction": "Florida"}).status_code == 503
    assert client.get("/health").json()["species"] == 0


def test_release_files_are_downloaded_once(monkeypatch, tmp_path):
    downloads = []

    class Blob:
        def __init__(self, name):
            self.name = name

        def exists(self):
            return not self.name.endswith("missing.csv")

        def download_to_filename(self, path):
            downloads.append(self.name)
            with open(path, "w") as f:
                f.write("x")

    monkeypatch.setattr(ls, "MODEL_DIR", str(tmp_path))
    monkeypatch.setattr(ls, "_bucket", type("Bucket", (), {"blob": lambda self, name: Blob(name)})())
    first = ls.download_release_file("release_1", "classes.csv")
    again = ls.download_release_file("release_1", "classes.csv")
    assert first == again == str(tmp_path / "release_1" / "classes.csv")
    assert downloads == ["models/zero-shot/release_1/classes.csv"]
    with pytest.raises(FileNotFoundError, match="no missing.csv"):
        ls.download_release_file("release_1", "missing.csv")
