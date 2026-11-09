"""Tests for location_service.py. They need a jurisdictions.geojson: JURISDICTIONS_FILE, or zero-shot's
geo/jurisdictions.geojson (built by src/zero-shot/jurisdictions.py); without one they're skipped.

    uv run pytest
"""
import io
import os
import sys
from fractions import Fraction

import pytest
from PIL import Image
from PIL.TiffImagePlugin import IFDRational

HERE = os.path.dirname(os.path.abspath(__file__))
SERVICE_DIR = os.path.dirname(HERE)
sys.path.insert(0, SERVICE_DIR)
import location_service as ls  # noqa: E402

GEOJSON = os.environ.get("JURISDICTIONS_FILE") or os.path.join(SERVICE_DIR, "..", "zero-shot", "geo",
                                                                 "jurisdictions.geojson")
pytestmark = pytest.mark.skipif(not os.path.exists(GEOJSON), reason=f"no {GEOJSON}")


@pytest.fixture(scope="module")
def service():
    ls.JURISDICTIONS_FILE = GEOJSON
    return ls.LocationService()


@pytest.fixture(scope="module")
def client(service):
    from fastapi.testclient import TestClient
    return TestClient(ls.create_app(service))


def photo(lat=None, lon=None, taken=None, offset=None, error=None, fmt="JPEG"):
    """A small image with GPS and date written into its EXIF, as a phone would."""
    image = Image.new("RGB", (32, 32), "steelblue")
    exif = Image.Exif()
    if lat is not None:
        def dms(x):
            x = abs(x)
            d = int(x)
            m = int((x - d) * 60)
            s = (x - d - m / 60) * 3600
            return tuple(IFDRational(Fraction(v).limit_denominator(10000)) for v in (d, m, s))
        gps = exif.get_ifd(ls.GPS_IFD)
        gps.update({ls.GPS_LAT_REF: "N" if lat >= 0 else "S", ls.GPS_LAT: dms(lat),
                    ls.GPS_LON_REF: "E" if lon >= 0 else "W", ls.GPS_LON: dms(lon)})
        if error is not None:
            gps[ls.GPS_ERROR] = IFDRational(Fraction(error))
    if taken:
        details = exif.get_ifd(ls.EXIF_IFD)
        details[ls.DATETIME_ORIGINAL] = taken
        if offset:
            details[ls.OFFSET_ORIGINAL] = offset
    buf = io.BytesIO()
    image.save(buf, format=fmt, exif=exif)
    return buf.getvalue()


# -- the shared lookup ---------------------------------------------------------
def test_locate_matches_zero_shot_copy():
    zero_shot = os.path.join(SERVICE_DIR, "..", "zero-shot", "locate.py")
    if not os.path.exists(zero_shot):
        pytest.skip("src/zero-shot not checked out")
    with open(zero_shot) as a, open(os.path.join(SERVICE_DIR, "locate.py")) as b:
        assert a.read() == b.read(), "locate.py differs from src/zero-shot/locate.py: copy it over"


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
    assert (ctx.latitude, ctx.longitude) == (27.98, -83.6)            # rounded to ~1 km
    assert ctx.photo_taken_at == "2026-11-08T07:15:00-05:00"
    assert (ctx.catch_date, ctx.date_source) == ("2026-11-08", "photo")


def test_photo_heic(service):
    pytest.importorskip("pillow_heif")
    ctx = service.from_photo(photo(19.60, -156.60, "2026:06:01 10:00:00", fmt="HEIF"))
    assert ctx.found and ctx.jurisdiction == "Federal - Western Pacific" and ctx.nearest_state == "Hawaii"


def test_photo_eastern_longitude_aleutians(service):
    ctx = service.from_photo(photo(52.93, 173.20))                    # Attu Island, east of 180
    assert ctx.jurisdiction == "Alaska"


def test_photo_southern_hemisphere_is_outside(service):
    ctx = service.from_photo(photo(-33.86, 151.21))                   # Sydney
    assert ctx.found and ctx.kind == "none" and ctx.label == ls.OUTSIDE


def test_photo_rounding_keeps_sign(service):
    ctx = service.from_photo(photo(-33.8688, 151.2093))
    assert (ctx.latitude, ctx.longitude) == (-33.87, 151.21)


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
    ctx = service.from_request(ls.LocateRequest(latitude=29.22, longitude=-94.72, accuracy_m=20,
                                                client_date="2026-11-09"))
    assert ctx.jurisdiction == "Texas" and ctx.source == "device" and ctx.needs_confirmation
    assert (ctx.catch_date, ctx.date_source) == ("2026-11-09", "client")


def test_device_gps_with_photo_date(service):
    ctx = service.from_request(ls.LocateRequest(latitude=29.22, longitude=-94.72, client_date="2026-11-09",
                                                photo_taken_at="2026-11-07T18:00:00"))
    assert (ctx.catch_date, ctx.date_source, ctx.photo_age_days) == ("2026-11-07", "photo", 2)


def test_manual_date_overrides(service):
    ctx = service.from_request(ls.LocateRequest(jurisdiction="Maine", catch_date="2026-05-01",
                                                photo_taken_at="2026-11-07T18:00:00", client_date="2026-11-09"))
    assert (ctx.catch_date, ctx.date_source) == ("2026-05-01", "manual")


def test_manual_choices(service):
    state = service.from_request(ls.LocateRequest(jurisdiction="Florida"))
    assert (state.kind, state.nearest_state, state.source, state.needs_confirmation) == ("state", "Florida", "manual", False)
    federal = service.from_request(ls.LocateRequest(jurisdiction="Federal - Gulf", nearest_state="Texas"))
    assert (federal.kind, federal.nearest_state, federal.label) == ("federal", "Texas", "Federal waters (Gulf), off Texas")
    outside = service.from_request(ls.LocateRequest(jurisdiction=ls.OUTSIDE))
    assert (outside.jurisdiction, outside.kind) == ("none", "none")


def test_manual_unknown(service):
    with pytest.raises(ValueError):
        service.from_request(ls.LocateRequest(jurisdiction="Atlantis"))
    with pytest.raises(ValueError):
        service.from_request(ls.LocateRequest(jurisdiction="Federal - Gulf", nearest_state="Atlantis"))


@pytest.mark.parametrize("body", [
    {"latitude": 95, "longitude": -80},                             # impossible latitude
    {"latitude": 27, "longitude": 200},                             # impossible longitude
    {"latitude": 27},                                               # half a position
    {},                                                             # nothing
    {"latitude": 27, "longitude": -80, "jurisdiction": "Florida"},  # both
])
def test_bad_requests(body):
    with pytest.raises(ValueError):
        ls.LocateRequest(**body)


# -- HTTP ---------------------------------------------------------------------------
def test_http(client):
    assert client.get("/health").json()["jurisdictions"] == 58
    choices = client.get("/jurisdictions").json()
    assert len(choices["states"]) == 51 and len(choices["federal"]) == 7 and choices["outside"] == ls.OUTSIDE

    r = client.post("/locate/photo", files={"file": ("fish.jpg", photo(27.95, -82.46), "image/jpeg")},
                    data={"client_date": "2026-11-09"})
    assert r.status_code == 200 and r.json()["jurisdiction"] == "Florida" and r.json()["needs_confirmation"] is False

    assert client.post("/locate/photo", files={"file": ("empty.jpg", b"", "image/jpeg")}).status_code == 400
    assert client.post("/locate/photo", files={"file": ("x.jpg", b"text", "image/jpeg")}).status_code == 400

    r = client.post("/locate", json={"latitude": 41.40, "longitude": -67.80, "accuracy_m": 15})
    assert r.status_code == 200 and r.json()["jurisdiction"] == "Federal - New England"
    assert client.post("/locate", json={"latitude": 95, "longitude": 0}).status_code == 422
    assert client.post("/locate", json={"jurisdiction": "Atlantis"}).status_code == 400
    assert client.post("/locate", json={"jurisdiction": "Maine", "catch_date": "May 1"}).status_code == 400
