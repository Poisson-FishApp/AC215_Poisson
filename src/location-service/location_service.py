#!/usr/bin/env python
"""
Where and when a fish was caught: the regulatory jurisdiction and the catch date, for the classifier
(zero-shot-deploy weighs the classes by jurisdiction) and the regulations search (llm-rag: which state's
or federal rules, and which season).

  1. Pull jurisdictions.geojson from the same zero-shot release zero-shot-deploy serves
     (gs://<BUCKET>/<RELEASE_PREFIX>/<release>/), so a jurisdiction found here is one the classes know
  2. Locate the catch from the photo's GPS (EXIF), the device's GPS, or the angler's manual choice
  3. Pick the catch date: the photo's date, else the client's local date, unless the angler sets it
  4. Return a LocationContext: jurisdiction, kind, nearest state, catch date, whether to confirm it
  5. List the species that may be around a jurisdiction (the explore map): the release's classes.csv
     says, for each class the classifier knows, the states and waters where it is home or nearby

Coordinates are never logged or stored here; responses carry them rounded to ~10 m (4 decimals), which
the app keeps only in the angler's own catch log when they log a catch.

Usage:
  python location_service.py photo path/to/fish.jpg
  python location_service.py point 27.98 -83.60 [--accuracy-m 30]
  python location_service.py serve [--port 8003]    # POST /locate/photo, POST /locate, GET /jurisdictions,
                                                    # GET /species?jurisdiction=, GET /health
"""

# -- IMPORTS ----------------------------------------------
import argparse
import csv
import datetime as dt
import io
import json
import os
import re
import sys
import tempfile

from locate import Locator
from PIL import Image
from pillow_heif import register_heif_opener
from pydantic import BaseModel, Field, model_validator

register_heif_opener()  # lets PIL read iPhone HEIC photos' EXIF

# -- CONFIG -----------------------------------------------
PROJECT_ID = os.environ.get("GCP_PROJECT", "ac215-poisson")
BUCKET = os.environ.get("GCS_BUCKET", "poisson-app")
RELEASE_PREFIX = os.environ.get("RELEASE_PREFIX", "models/zero-shot")  # where zero-shot's cli.py --publish uploads
MODEL_RELEASE = os.environ.get("MODEL_RELEASE", "latest")  # keep the same as zero-shot-deploy's
MODEL_DIR = os.environ.get("MODEL_DIR", os.path.join(tempfile.gettempdir(), "poisson-location"))
# A local jurisdictions.geojson instead of the bucket (development and tests)
JURISDICTIONS_FILE = os.environ.get("JURISDICTIONS_FILE")
# A local classes.csv instead of the release's (development and tests); the species list for the map
SPECIES_FILE = os.environ.get("SPECIES_FILE")
PORT = int(os.environ.get("PORT", "8003"))

OUTSIDE = "Outside US waters"
COORD_DECIMALS = 4  # ~10 m: a fishing spot, for the angler's own catch log (never stored here)
PHOTO_ACCURACY_M = 50  # a phone's GPS when the photo doesn't say
MAX_ALTERNATIVES_KM = 10  # beyond this the GPS is too vague to suggest neighbours: ask instead

# EXIF tags
GPS_IFD, EXIF_IFD = 0x8825, 0x8769
GPS_LAT_REF, GPS_LAT, GPS_LON_REF, GPS_LON, GPS_ERROR = 1, 2, 3, 4, 31
DATETIME, DATETIME_ORIGINAL, OFFSET_ORIGINAL = 306, 36867, 36881


# -- RESPONSE ---------------------------------------------
class LocationContext(BaseModel):
    """Where and when the fish was caught: what api-service passes to zero-shot-deploy and llm-rag."""

    found: bool = Field(description="False when a photo had no usable GPS: ask for the device's GPS or a manual choice")
    jurisdiction: str | None = Field(None, description="A state, 'Federal - <region>', or 'none' (outside US waters)")
    kind: str | None = Field(None, description="state, federal or none")
    nearest_state: str | None = Field(
        None, description="The state the angler likely lands in (federal waters: its rules usually apply too)"
    )
    label: str | None = Field(None, description="For the 'Is this where you caught it?' question")
    latitude: float | None = Field(None, description="Rounded to ~10 m (4 decimals)")
    longitude: float | None = None
    accuracy_m: float | None = Field(None, description="GPS uncertainty used for `alternatives`")
    alternatives: list[str] = Field([], description="Other jurisdictions within the GPS uncertainty (up to 10 km)")
    catch_date: str | None = Field(
        None, description="YYYY-MM-DD: the day the fish was caught, for seasons and bag limits"
    )
    date_source: str | None = Field(None, description="photo, client, manual, or server (no other date given)")
    photo_taken_at: str | None = Field(
        None, description="The photo's EXIF date and time (local, with offset if recorded)"
    )
    photo_age_days: int | None = Field(
        None, description="Days between the photo and today: old photos may predate today's rules"
    )
    source: str | None = Field(None, description="photo, device or manual: where the location came from")
    needs_confirmation: bool = Field(
        True, description="False only for a photo's GPS or a manual choice: then classify right away"
    )
    release: str | None = Field(None, description="The zero-shot release the boundaries come from")


class LocateRequest(BaseModel):
    """Either the device's GPS (latitude, longitude, accuracy_m) or a manual jurisdiction."""

    latitude: float | None = Field(None, ge=-90, le=90)
    longitude: float | None = Field(None, ge=-180, le=180)
    accuracy_m: float | None = Field(None, ge=0, description="The browser's reported accuracy")
    jurisdiction: str | None = Field(None, description=f"A name from GET /jurisdictions, or '{OUTSIDE}'")
    nearest_state: str | None = Field(
        None, description="Manual federal choice: the state the angler lands in, if asked"
    )
    catch_date: str | None = Field(None, description="YYYY-MM-DD set by the angler (overrides the others)")
    photo_taken_at: str | None = Field(None, description="The photo's date from POST /locate/photo, if it had one")
    client_date: str | None = Field(None, description="The device's local date, YYYY-MM-DD")

    @model_validator(mode="after")
    def one_kind_of_location(self):
        has_point = self.latitude is not None and self.longitude is not None
        if has_point == bool(self.jurisdiction):
            raise ValueError("Give either latitude and longitude, or a jurisdiction")
        return self


# -- BOUNDARIES AND SPECIES ------------------------------
_bucket = None


def get_bucket():
    global _bucket
    if _bucket is None:
        from google.cloud import storage

        _bucket = storage.Client(project=PROJECT_ID).bucket(BUCKET)
    return _bucket


def download_release_file(release, filename):
    """gs://<BUCKET>/<RELEASE_PREFIX>/<release>/<filename>, cached under MODEL_DIR; returns its path."""
    path = os.path.join(MODEL_DIR, release, filename)
    if not os.path.exists(path):  # cached from an earlier start
        os.makedirs(os.path.dirname(path), exist_ok=True)
        blob = get_bucket().blob(f"{RELEASE_PREFIX}/{release}/{filename}")
        if not blob.exists():
            raise FileNotFoundError(f"{release} has no {filename}: publish a newer zero-shot release")
        print(f"Downloading gs://{BUCKET}/{blob.name}")
        blob.download_to_filename(path + ".part")
        os.replace(path + ".part", path)
    return path


def download_jurisdictions():
    """jurisdictions.geojson from the release (latest, or MODEL_RELEASE); returns (path, release)."""
    if JURISDICTIONS_FILE:
        return JURISDICTIONS_FILE, "local file"
    bucket = get_bucket()
    release = MODEL_RELEASE
    if release == "latest":
        # Newest release_<timestamp> with release.json (uploaded last, so the release is complete)
        pattern = re.compile(rf"^{re.escape(RELEASE_PREFIX)}/(release_(\d+))/release\.json$")
        found = [
            (int(m.group(2)), m.group(1))
            for blob in bucket.list_blobs(prefix=f"{RELEASE_PREFIX}/release_")
            if (m := pattern.match(blob.name))
        ]
        if not found:
            raise FileNotFoundError(f"No release under gs://{BUCKET}/{RELEASE_PREFIX}/: has zero-shot published one?")
        release = max(found)[1]
    return download_release_file(release, "jurisdictions.geojson"), release


def download_species(release):
    """classes.csv: the same release's, so its jurisdiction names are the boundaries'. Returns its path."""
    if SPECIES_FILE:
        return SPECIES_FILE
    if JURISDICTIONS_FILE:  # a local boundaries file and no local species: no species list
        raise FileNotFoundError("SPECIES_FILE isn't set")
    return download_release_file(release, "classes.csv")


def _split(value):
    return [part for part in (value or "").split("|") if part]


class SpeciesIndex:
    """For each jurisdiction, the classes that are home there and those that are nearby (zero-shot's
    tiers: GBIF records in the state and its waters, and in its neighbours). non_fish is left out."""

    def __init__(self, path):
        self.home, self.nearby = {}, {}
        count = 0
        with open(path, newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                if row["class_key"] == "non_fish":
                    continue
                count += 1
                entry = {
                    "species": row["class_key"],
                    "common_name": row.get("common_name") or None,
                    "scientific_name": row.get("scientific_name") or None,
                    "kind": row.get("kind") or "fish",
                    "rag_keys": _split(row.get("rag_keys")),  # what the regulations search looks for
                    "regulated": bool(_split(row.get("rag_keys"))),  # the regulations name it, or its group
                }
                home = _split(row.get("home_states"))
                for place in home:
                    self.home.setdefault(place, []).append(entry)
                for place in _split(row.get("nearby_states")):
                    if place not in home:
                        self.nearby.setdefault(place, []).append(entry)
        self.count = count

    @staticmethod
    def _order(entries):
        # Regulated first (those the chat can answer about), then by name
        return sorted(
            entries, key=lambda e: (not e["regulated"], (e["common_name"] or e["scientific_name"] or "").lower())
        )

    def around(self, jurisdiction):
        return {
            "home": self._order(self.home.get(jurisdiction, [])),
            "nearby": self._order(self.nearby.get(jurisdiction, [])),
        }


# -- EXIF -------------------------------------------------
def _degrees(dms, ref):
    d, m, s = (float(v) for v in dms)
    value = d + m / 60 + s / 3600
    return -value if str(ref).upper().startswith(("S", "W")) else value


def read_exif(image_bytes):
    """The photo's GPS position and its uncertainty (None if absent or unusable) and its date taken."""
    try:
        exif = Image.open(io.BytesIO(image_bytes)).getexif()  # reads the metadata, not the pixels
    except Exception as e:
        raise ValueError(f"Could not read the image: {e}") from e
    gps, details = exif.get_ifd(GPS_IFD), exif.get_ifd(EXIF_IFD)
    position = None
    try:
        lat = _degrees(gps[GPS_LAT], gps.get(GPS_LAT_REF, "N"))
        lon = _degrees(gps[GPS_LON], gps.get(GPS_LON_REF, "E"))
        if -90 <= lat <= 90 and -180 <= lon <= 180 and (lat, lon) != (0, 0):  # (0, 0): a blank GPS fix
            error = gps.get(GPS_ERROR)
            position = (lat, lon, float(error) if error else PHOTO_ACCURACY_M)
    except (KeyError, TypeError, ValueError, ZeroDivisionError):
        pass
    taken = details.get(DATETIME_ORIGINAL) or exif.get(DATETIME)
    taken_at = None
    if taken:
        try:
            taken_at = dt.datetime.strptime(str(taken).strip(), "%Y:%m:%d %H:%M:%S").isoformat()
            offset = details.get(OFFSET_ORIGINAL)
            if offset and re.fullmatch(r"[+-]\d\d:\d\d", str(offset)):
                taken_at += str(offset)
        except ValueError:
            taken_at = None
    return position, taken_at


# -- LOCATING ---------------------------------------------
def choose_date(catch_date=None, photo_taken_at=None, client_date=None):
    """(catch_date, date_source, photo_age_days): the angler's date, else the photo's, else the client's."""
    today = _parse_date(client_date) or dt.date.today()
    photo_day = dt.date.fromisoformat(photo_taken_at[:10]) if photo_taken_at else None
    age = (today - photo_day).days if photo_day else None
    if catch_date:
        return _parse_date(catch_date, "catch_date").isoformat(), "manual", age
    if photo_day:
        return photo_day.isoformat(), "photo", age
    if client_date:
        return today.isoformat(), "client", age
    return today.isoformat(), "server", age


def _parse_date(value, field="client_date"):
    if not value:
        return None
    try:
        return dt.date.fromisoformat(value)
    except ValueError as e:
        raise ValueError(f"{field} should be YYYY-MM-DD, not {value!r}") from e


def label(found):
    if found["kind"] == "state":
        return found["jurisdiction"]
    if found["kind"] == "federal":
        region = found["jurisdiction"].removeprefix("Federal - ")
        return f"Federal waters ({region})" + (f", off {found['nearest_state']}" if found.get("nearest_state") else "")
    return OUTSIDE


class LocationService:
    def __init__(self):
        path, self.release = download_jurisdictions()
        self.locator = Locator(path)
        self.states = sorted(n for n in self.locator.names if not n.startswith("Federal - "))
        self.federal = sorted(n for n in self.locator.names if n.startswith("Federal - "))
        print(
            f"Loaded jurisdictions from {self.release}: {len(self.states)} states, {len(self.federal)} federal regions"
        )
        # The species list is optional: without it (an older release, a local boundaries file) the
        # rest works and GET /species answers 503
        try:
            self.species_index = SpeciesIndex(download_species(self.release))
            print(f"Loaded {self.species_index.count} species")
        except FileNotFoundError as e:
            self.species_index = None
            print(f"No species list: {e}")

    def _at(self, lat, lon, accuracy_m, source, needs_confirmation, dates):
        found = self.locator.locate(lat, lon)
        radius_km = min((accuracy_m or 0) / 1000, MAX_ALTERNATIVES_KM)
        alternatives = [n for n in self.locator.nearby(lat, lon, radius_km) if n != found["jurisdiction"]]
        return LocationContext(
            found=True,
            **found,
            label=label(found),
            latitude=round(lat, COORD_DECIMALS),
            longitude=round(lon, COORD_DECIMALS),
            accuracy_m=accuracy_m,
            alternatives=alternatives,
            source=source,
            needs_confirmation=needs_confirmation,
            release=self.release,
            **dates,
        )

    def from_photo(self, image_bytes, client_date=None):
        """The photo's own GPS needs no confirmation: classify right away."""
        position, taken_at = read_exif(image_bytes)
        catch_date, date_source, age = choose_date(photo_taken_at=taken_at, client_date=client_date)
        dates = {
            "catch_date": catch_date,
            "date_source": date_source,
            "photo_taken_at": taken_at,
            "photo_age_days": age,
        }
        if position is None:
            return LocationContext(found=False, needs_confirmation=True, release=self.release, **dates)
        lat, lon, accuracy_m = position
        return self._at(lat, lon, accuracy_m, "photo", False, dates)

    def from_request(self, req):
        catch_date, date_source, age = choose_date(req.catch_date, req.photo_taken_at, req.client_date)
        dates = {
            "catch_date": catch_date,
            "date_source": date_source,
            "photo_taken_at": req.photo_taken_at,
            "photo_age_days": age,
        }
        if req.jurisdiction is None:
            # The device's GPS: where the phone is now, maybe not where the fish was caught
            return self._at(req.latitude, req.longitude, req.accuracy_m, "device", True, dates)
        return self.manual(req.jurisdiction, req.nearest_state, dates)

    def manual(self, name, nearest_state, dates):
        """The angler's own choice: no confirmation needed."""
        if name == OUTSIDE or name == "none":
            found = {"jurisdiction": "none", "kind": "none", "nearest_state": None}
        elif name in self.states:
            found = {"jurisdiction": name, "kind": "state", "nearest_state": name}
        elif name in self.federal:
            if nearest_state and nearest_state not in self.states:
                raise ValueError(f"Unknown nearest_state {nearest_state!r}")
            found = {"jurisdiction": name, "kind": "federal", "nearest_state": nearest_state}
        else:
            raise ValueError(f"Unknown jurisdiction {name!r}: see GET /jurisdictions")
        return LocationContext(
            found=True,
            **found,
            label=label(found),
            source="manual",
            needs_confirmation=False,
            release=self.release,
            **dates,
        )

    def jurisdictions(self):
        return {"states": self.states, "federal": self.federal, "outside": OUTSIDE}

    def species(self, jurisdiction):
        """The species that may be around: {jurisdiction, label, home: [...], nearby: [...]}. Each entry
        {species, common_name, scientific_name, kind, rag_keys, regulated}. Outside US waters: no lists."""
        if self.species_index is None:
            raise LookupError("No species list in this release")
        if jurisdiction in (OUTSIDE, "none"):
            return {"jurisdiction": "none", "label": OUTSIDE, "home": [], "nearby": []}
        if jurisdiction not in self.states and jurisdiction not in self.federal:
            raise ValueError(f"Unknown jurisdiction {jurisdiction!r}: see GET /jurisdictions")
        kind = "federal" if jurisdiction in self.federal else "state"
        found = {"jurisdiction": jurisdiction, "kind": kind, "nearest_state": None}
        return {"jurisdiction": jurisdiction, "label": label(found), **self.species_index.around(jurisdiction)}


# -- SERVER -----------------------------------------------
def create_app(service):
    from fastapi import FastAPI, File, Form, HTTPException, UploadFile

    app = FastAPI(title="Poisson location")

    @app.get("/health")
    def health():
        return {
            "status": "ok",
            "release": service.release,
            "jurisdictions": len(service.states) + len(service.federal),
            "species": service.species_index.count if service.species_index else 0,
        }

    @app.get("/jurisdictions")
    def jurisdictions():
        return service.jurisdictions()

    @app.get("/species")
    def species(jurisdiction: str):
        try:
            return service.species(jurisdiction)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        except LookupError as e:
            raise HTTPException(status_code=503, detail=str(e)) from e

    @app.post("/locate/photo", response_model=LocationContext)
    async def locate_photo(file: UploadFile = File(...), client_date: str | None = Form(None)):
        image = await file.read()
        if not image:
            raise HTTPException(status_code=400, detail="The uploaded file is empty")
        try:
            return service.from_photo(image, client_date)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e

    @app.post("/locate", response_model=LocationContext)
    def locate(req: LocateRequest):
        try:
            return service.from_request(req)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e

    return app


# -- MAIN -------------------------------------------------
def parse_args():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="command", required=True)

    photo = sub.add_parser("photo", help="locate a photo from its GPS (EXIF)")
    photo.add_argument("image", help="path to the image")

    point = sub.add_parser("point", help="locate a latitude and longitude")
    point.add_argument("latitude", type=float)
    point.add_argument("longitude", type=float)
    point.add_argument("--accuracy-m", type=float, default=None)

    srv = sub.add_parser("serve", help="run the HTTP server")
    srv.add_argument("--host", default="0.0.0.0")
    srv.add_argument("--port", type=int, default=PORT)
    return p.parse_args()


def main():
    args = parse_args()
    service = LocationService()

    try:
        if args.command == "photo":
            with open(args.image, "rb") as f:
                result = service.from_photo(f.read())
        elif args.command == "point":
            result = service.from_request(
                LocateRequest(latitude=args.latitude, longitude=args.longitude, accuracy_m=args.accuracy_m)
            )
        else:
            import uvicorn

            uvicorn.run(create_app(service), host=args.host, port=args.port)
            return
    except ValueError as e:
        sys.exit(str(e))
    print(json.dumps(result.model_dump(), indent=2))


if __name__ == "__main__":
    main()
