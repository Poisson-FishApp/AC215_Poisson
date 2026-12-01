#!/usr/bin/env python
"""Build geo/jurisdictions.geojson: the regulatory jurisdiction of any point, for locate.py.

    state     a state's land and its legal state waters (Submerged Lands Act boundary: 3 nautical
              miles, 9 off Texas and Gulf Florida), from MarineCadastre's Federal and State Waters
    federal   the rest of the US Exclusive Economic Zone (200 nm), split into the fishery management
              council regions of 50 CFR 600.105: New England, Mid-Atlantic, South Atlantic, Gulf,
              Pacific (WA/OR/CA), North Pacific (Alaska), Western Pacific (Hawaii)
    lake      the Great Lakes (and Lake Champlain): all state waters, no federal waters. Which state is
              decided by locate.py: the nearest lake state's shore, or none if Canada's is nearer
              (the international boundary runs roughly down the middle)
    canada    Canada's land near the lakes, only for that comparison

Territories (Puerto Rico, Guam, ...) and their waters are left out, as everywhere else. Everything
outside these is "none": no location prior. The council lines are coded below from 50 CFR 600.105;
MarineCadastre calls its boundaries approximate, "for visual purposes", which is fine for picking
classes and for a jurisdiction the angler then confirms.

Inputs in geo/ (not in git): FederalStateWaters.zip (marinecadastre.gov/downloads/data/mc/),
cb_*_us_state_500k.zip (Census), ne_10m_lakes.zip and ne_10m_land.zip (Natural Earth).

It also writes geo/federal_waters.json: each federal region as a GBIF download area (like
coastal_regions.py's state waters), with the states and other federal regions it touches.

Usage:
    uv run python jurisdictions.py        # -> geo/jurisdictions.geojson, geo/federal_waters.json; checks known points
"""

# -- IMPORTS ----------------------------------------------
import glob
import json
import os
import sys

import geopandas as gpd
import shapely
import shapely.wkt
from coastal_regions import foreign_land
from shapely.geometry import MultiPolygon, Polygon, box, mapping
from shapely.geometry.polygon import orient

# The jurisdiction lookup lives in location-service, which uses it for anglers; the pipeline runs
# inside the repo (uv run, or zero-shot-cli, which mounts it), so it's imported from there
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "location-service"))
import locate  # noqa: E402

# -- CONFIG -----------------------------------------------
HERE = os.path.dirname(os.path.abspath(__file__))
GEO_DIR = os.path.join(HERE, "geo")
WATERS_ZIP = os.path.join(GEO_DIR, "FederalStateWaters.zip")
OUT = os.path.join(GEO_DIR, "jurisdictions.geojson")
# The federal regions as GBIF download areas, like coastal_regions.py's state_waters.json
FEDERAL_JSON = os.path.join(GEO_DIR, "federal_waters.json")
MAX_VERTICES = 2000
FEDERAL_CODES = {
    "Federal - New England": "FED-NE",
    "Federal - Mid-Atlantic": "FED-MA",
    "Federal - South Atlantic": "FED-SA",
    "Federal - Gulf": "FED-GULF",
    "Federal - Pacific": "FED-PAC",
    "Federal - North Pacific": "FED-NPAC",
    "Federal - Western Pacific": "FED-WPAC",
}
TERRITORIES = {"AS", "GU", "MP", "PR", "VI"}
# MarineCadastre's names that differ from the Census ones
RENAMES = {"Washington DC": "District of Columbia"}
SIMPLIFY_DEG = 0.002  # ~200 m: far below GPS error at sea and the 3 nm bands
# 50 CFR 600.105 (a)-(c), as lon/lat. New England / Mid-Atlantic: from the CT-RI-NY point
# (41°18'16.249" N, 71°54'28.477" W) on a bearing of S 37°22'32.75" E to the EEZ edge
NE_MA_START = (-71.907910, 41.304514)
NE_MA_BEARING = 180 - (37 + 22 / 60 + 32.75 / 3600)  # degrees from north
# Mid-Atlantic / South Atlantic: due east from the VA-NC seaward boundary at 36°33'01" N
MA_SA_LAT = 36 + 33 / 60 + 1 / 3600
# South Atlantic / Gulf: 83° W from the EEZ edge north to 24°35' N, east along it through Rebecca
# and Quicksand Shoals to the Marquesas Keys, then through the Keys to the mainland at the eastern
# end of Florida Bay (the Keys part approximated by straight segments). From there the line crosses the
# Everglades and runs up the middle of the peninsula (81.6° W), so Florida's east coast stays Atlantic
GULF_SIDE = Polygon(
    [
        (-99, 17),
        (-83, 17),
        (-83, 24 + 35 / 60),
        (-82.0, 24 + 35 / 60),
        (-81.25, 24.62),
        (-80.65, 24.85),
        (-80.45, 25.20),
        (-81.6, 25.6),
        (-81.6, 31.5),
        (-99, 31.5),
    ]
)
# The regions, and the states whose waters a region touches (for the nearest state at sea)
COUNCILS = {
    "Federal - New England": ["ME", "NH", "MA", "RI", "CT"],
    "Federal - Mid-Atlantic": ["NY", "NJ", "PA", "DE", "MD", "VA"],
    "Federal - South Atlantic": ["NC", "SC", "GA", "FL"],
    "Federal - Gulf": ["FL", "AL", "MS", "LA", "TX"],
    "Federal - Pacific": ["WA", "OR", "CA"],
    "Federal - North Pacific": ["AK"],
    "Federal - Western Pacific": ["HI"],
}
GREAT_LAKES = {
    "Lake Superior",
    "Lake Michigan",
    "Lake Huron",
    "Lake Erie",
    "Lake Ontario",
    "Lake Champlain",
    "Lake of the Woods",
    "Lake St. Clair",
}
LAKE_STATES = ["MN", "WI", "MI", "IL", "IN", "OH", "PA", "NY", "VT"]


# -- HELPERS --------------------------------------------------
def read_zip(pattern, inner=""):
    paths = sorted(glob.glob(os.path.join(GEO_DIR, pattern)))
    if not paths:
        raise SystemExit(f"No {pattern} in {GEO_DIR}")
    return gpd.read_file(f"zip://{paths[-1]}{inner}").to_crs(4326)


def ne_side():
    """Everything north-east of the New England / Mid-Atlantic line."""
    import math

    lon0, lat0 = NE_MA_START
    km = 900  # well past the EEZ edge
    b = math.radians(NE_MA_BEARING)
    lat1 = lat0 + km * math.cos(b) / 111.0
    lon1 = lon0 + km * math.sin(b) / (111.0 * math.cos(math.radians((lat0 + lat1) / 2)))
    return Polygon([(lon0, lat0), (lon1, lat1), (-40, lat1), (-40, 50), (lon0, 50)])


def split_federal(federal, state_waters):
    """The federal waters as {region: geometry}; pieces off the territories are dropped."""
    touches = {}
    for part in shapely.get_parts(federal):
        near = [code for code, geom in state_waters.items() if part.buffer(0.05).intersects(geom)]
        if near:
            touches.setdefault(frozenset(near), []).append(part)
    regions = {name: [] for name in COUNCILS}
    for near, parts in touches.items():
        geom = shapely.union_all(parts)
        if near & {"AK"}:
            regions["Federal - North Pacific"].append(geom)
        elif near & {"HI"}:
            regions["Federal - Western Pacific"].append(geom)
        elif near & {"WA", "OR", "CA"}:
            regions["Federal - Pacific"].append(geom)
        else:  # Atlantic and Gulf: one piece, split by the councils' lines
            gulf = geom.intersection(GULF_SIDE)
            atlantic = geom.difference(GULF_SIDE)
            new_england = atlantic.intersection(ne_side())
            rest = atlantic.difference(ne_side())
            regions["Federal - Gulf"].append(gulf)
            regions["Federal - New England"].append(new_england)
            regions["Federal - South Atlantic"].append(rest.intersection(box(-90, 0, -40, MA_SA_LAT)))
            regions["Federal - Mid-Atlantic"].append(rest.difference(box(-90, 0, -40, MA_SA_LAT)))
    return {name: shapely.union_all(parts) for name, parts in regions.items() if parts}


def gbif_wkt(geom):
    """The region as WKT GBIF accepts: valid, outer rings counter-clockwise, at most MAX_VERTICES."""
    tolerance = 0.01
    for _ in range(12):
        simple = shapely.make_valid(geom.simplify(tolerance, preserve_topology=True))
        parts = [orient(p, 1.0) for p in shapely.get_parts(simple) if isinstance(p, Polygon) and p.area > 1e-3]
        simple = MultiPolygon(parts) if len(parts) > 1 else parts[0]
        if len(shapely.get_coordinates(simple)) <= MAX_VERTICES:
            break
        tolerance *= 1.5
    return shapely.wkt.dumps(simple, rounding_precision=3), len(shapely.get_coordinates(simple))


def write_federal_waters(features):
    """geo/federal_waters.json: each federal region as a GBIF download area (gbif_species.py), with the
    states and other regions it touches (gbif_pools.py's nearby tiers)."""
    federal = {f["name"]: f["geometry"] for f in features if f["kind"] == "federal"}
    states = {f["code"]: f["geometry"] for f in features if f["kind"] == "state"}
    out = {}
    for name, geom in federal.items():
        grown = geom.buffer(0.02)
        wkt, vertices = gbif_wkt(geom)
        out[FEDERAL_CODES[name]] = {
            "name": name,
            "gadm": None,
            "waters": wkt,
            "vertices": vertices,
            "states": sorted(code for code, g in states.items() if grown.intersects(g)),
            "federal_neighbours": sorted(
                FEDERAL_CODES[o] for o, g in federal.items() if o != name and grown.intersects(g)
            ),
        }
        print(
            f"  {FEDERAL_CODES[name]:9s} {name:26s} {vertices:5d} vertices; touches {' '.join(out[FEDERAL_CODES[name]]['states'])}"
            f" | {' '.join(out[FEDERAL_CODES[name]]['federal_neighbours']) or '-'}"
        )
    with open(FEDERAL_JSON, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=1)
    print(f"Wrote {FEDERAL_JSON}")


# -- MAIN --------------------------------------------------
def main():
    census = read_zip("cb_*_us_state_500k.zip")
    census = census[~census.STUSPS.isin(TERRITORIES)]
    code_of = dict(zip(census.NAME, census.STUSPS))
    name_of = {code: name for name, code in code_of.items()}

    waters = read_zip("FederalStateWaters.zip", "!FederalAndStateWaters.gdb")
    waters["name"] = waters.Jurisdicti.replace(RENAMES)
    federal = shapely.union_all(waters[waters.name == "Federal"].geometry)
    state_waters = {code_of[n]: g for n, g in zip(waters.name, waters.geometry) if n in code_of}
    print(
        f"State waters for {len(state_waters)} states; territories left out: "
        f"{', '.join(sorted(set(waters.name) - set(code_of) - {'Federal'}))}"
    )

    features = []
    for _, row in census.iterrows():
        geom = row.geometry
        if row.STUSPS in state_waters:
            geom = shapely.union_all([geom, state_waters[row.STUSPS]])
        features.append({"name": row.NAME, "code": row.STUSPS, "kind": "state", "geometry": geom})

    for name, geom in split_federal(federal, state_waters).items():
        features.append(
            {"name": name, "kind": "federal", "states": [name_of[c] for c in COUNCILS[name]], "geometry": geom}
        )

    lakes = read_zip("ne_10m_lakes.zip")
    lakes = lakes[lakes.name.isin(GREAT_LAKES)]
    us_land = shapely.union_all(census.geometry)
    lake_water = shapely.union_all(lakes.geometry).difference(us_land)
    print(f"Lakes: {', '.join(sorted(lakes.name))}")
    features.append(
        {"name": "Great Lakes", "kind": "lake", "states": [name_of[c] for c in LAKE_STATES], "geometry": lake_water}
    )
    # Foreign land without the slivers where Natural Earth's shoreline and the Census one disagree
    canada = foreign_land(us_land).intersection(box(-97, 40, -70, 52))
    features.append({"name": "Canada", "kind": "canada", "geometry": canada})

    collection = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "properties": {k: v for k, v in f.items() if k != "geometry"},
                "geometry": mapping(shapely.make_valid(f["geometry"].simplify(SIMPLIFY_DEG, preserve_topology=True))),
            }
            for f in features
        ],
    }
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(collection, f)
    print(f"Wrote {OUT}: {len(features)} jurisdictions, {os.path.getsize(OUT) / 1e6:.1f} MB")
    write_federal_waters(features)

    # Known points
    checks = [
        ("Tampa", 27.95, -82.46, "Florida"),
        ("Tampa Bay, on the water", 27.70, -82.60, "Florida"),
        ("Off Clearwater, 5 nm (inside Gulf Florida's 9 nm)", 27.98, -82.93, "Florida"),
        ("Off Clearwater, 40 nm", 27.98, -83.60, "Federal - Gulf"),
        ("Gulf Stream off Jupiter, 15 nm", 26.95, -79.78, "Federal - South Atlantic"),
        ("Off Jacksonville, 20 nm", 30.33, -81.00, "Federal - South Atlantic"),
        ("Off Savannah, 30 nm", 31.80, -80.40, "Federal - South Atlantic"),
        ("Florida Straits south of Key West", 24.30, -81.80, "Federal - South Atlantic"),
        ("Off Dry Tortugas, west of 83° W", 24.60, -83.20, "Federal - Gulf"),
        ("Off Galveston, 5 nm (inside Texas' 9 nm)", 29.22, -94.72, "Texas"),
        ("Off Galveston, 30 nm", 28.85, -94.40, "Federal - Gulf"),
        ("Off Oregon Inlet NC, 30 nm", 35.80, -75.00, "Federal - South Atlantic"),
        ("Off Virginia Beach, 30 nm", 36.85, -75.40, "Federal - Mid-Atlantic"),
        ("Georges Bank", 41.40, -67.80, "Federal - New England"),
        ("Long Island Sound", 41.10, -73.00, None),  # Connecticut or New York
        ("Chesapeake Bay", 38.00, -76.20, None),  # Maryland or Virginia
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
    lookup = locate.Locator(OUT)
    print("\nKnown points:")
    for label, lat, lon, expected in checks:
        found = lookup.locate(lat, lon)
        ok = expected is None or found["jurisdiction"] == expected
        print(
            f"  {'ok ' if ok else 'XX '} {label:48s} -> {found['jurisdiction']}"
            f"{' (nearest state ' + found['nearest_state'] + ')' if found['kind'] == 'federal' else ''}"
        )


if __name__ == "__main__":
    main()
