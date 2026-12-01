#!/usr/bin/env python
"""Each state's waters, for gbif_species.py: the sea, sounds and Great Lakes off its own shore.

GBIF gives records at sea no state (Florida: 47 mahi-mahi records inside its boundary, 1,772 just
offshore), so a state's area is its GADM boundary or its waters. The waters are grown outward from
the state's own shoreline over water only, WATER_KM in STEP_KM steps: Pennsylvania gets Lake Erie and
the tidal Delaware but not the Atlantic beyond New Jersey. Waters within FOREIGN_KM of another
country's land are left out (Bahamian reefs, Ontario's shore). Neighbouring states share waters.

Inputs in geo/ (not in git):
    cb_*_us_state_500k.zip            Census state outlines, clipped to the shoreline (US land)
    ne_10m_land.zip, ne_10m_lakes.zip Natural Earth (foreign land); the 110m files work, coarsely

Usage:
    uv run python coastal_regions.py                    # all states -> geo/state_waters.json
    uv run python coastal_regions.py --preview FL PA LA # also geo/preview_<STATE>.svg (or --preview all)
"""

# -- IMPORTS ----------------------------------------------
import argparse
import glob
import json
import math
import os

import geopandas as gpd
import shapely
from shapely.geometry import MultiPolygon, Polygon, box
from shapely.geometry.polygon import orient

# -- CONFIG -----------------------------------------------
HERE = os.path.dirname(os.path.abspath(__file__))
GEO_DIR = os.path.join(HERE, "geo")
OUT_JSON = os.path.join(GEO_DIR, "state_waters.json")
WATER_KM = 150
STEP_KM = 10
FOREIGN_KM = 20
SIMPLIFY_M = 1500  # GBIF needs simple polygons; 1.5 km is far below the 150 km reach
WORK_M = 1000  # detail kept while growing the waters (Alaska's fjords are slow at full detail)
MAX_VERTICES = 2000  # simplified further (Alaska's fjords) until under this, at most 8 times
ISLAND_FILL_KM2 = 200  # islands this small inside the waters are filled in (their records are in GADM anyway)
TERRITORIES = {"AS", "GU", "MP", "PR", "VI"}
# Bits of foreign land left over where Natural Earth's coast doesn't match the Census one are
# dropped below this size (degrees², about 1,000 km²). Separate islands count as foreign only
# beyond ISLAND_DEG (about 30 km) from US land: Bimini and Cuba do, stray coastal pieces don't
SLIVER_DEG2 = 0.1
ISLAND_DEG = 0.3
# Alaska's side of the 180° line, for clipping before and after reprojecting
ALASKA_BOX = box(-179.99, 45, -129, 75)
# Only foreign land near the US matters (Canada, Mexico, the Bahamas, Cuba): Natural Earth's world
# map is cut to this first, which makes the 10m files fast
NEAR_US_BOX = box(-180, 10, -50, 75)


# -- HELPERS --------------------------------------------------
def read(pattern):
    paths = sorted(glob.glob(os.path.join(GEO_DIR, pattern)))
    if not paths:
        raise SystemExit(f"No {pattern} in {GEO_DIR}")
    return paths[-1], gpd.read_file(f"zip://{paths[-1]}").to_crs(4326)


def polygons(geom):
    if geom.is_empty:
        return []
    return list(geom.geoms) if hasattr(geom, "geoms") else [geom]


def fill_small_holes(geom, min_area):
    """The geometry with holes (islands) smaller than min_area filled in: each hole keeps a few
    corners however much it's simplified, and Alaska's waters have hundreds."""
    filled = [
        Polygon(p.exterior, [h for h in p.interiors if Polygon(h).area >= min_area])
        for p in polygons(geom)
        if isinstance(p, Polygon)
    ]
    return shapely.union_all(filled)


def foreign_land(us_land):
    """Land outside the US, from Natural Earth (10m if present, else 110m)."""
    scale = "10m" if glob.glob(os.path.join(GEO_DIR, "ne_10m_land.zip")) else "110m"
    if scale == "110m":
        print("Warning: using Natural Earth 110m: foreign coasts are coarse, small islands are missing")
    _, land = read(f"ne_{scale}_land.zip")
    _, lakes = read(f"ne_{scale}_lakes.zip")
    land, lakes = land.clip(NEAR_US_BOX), lakes.clip(NEAR_US_BOX)
    land = land.union_all().difference(lakes.union_all())
    # A simplified outline is plenty for "how far from the US" and much faster to buffer
    near_us, island_reach = us_land.buffer(0.05), us_land.simplify(0.02).buffer(ISLAND_DEG)
    kept = []
    for part in polygons(land):
        if not part.intersects(near_us):
            if not part.intersects(island_reach):
                kept.append(part)  # islands: Bahamas, Cuba
        else:
            kept += [p for p in polygons(part.difference(near_us)) if p.area > SLIVER_DEG2]  # Canada, Mexico
    return shapely.union_all(kept)


def state_shape(state):
    """The state's outline; Alaska without the Aleutians past 180°, which would wrap around the map."""
    return state.geometry.intersection(ALASKA_BOX) if state.STUSPS == "AK" else state.geometry


def state_waters(state, us_land, foreign):
    """The state's waters (lon/lat), or None for a state with no shore."""
    geom = state_shape(state)
    c = geom.centroid
    local = f"+proj=aeqd +lat_0={c.y} +lon_0={c.x} +datum=WGS84 +units=m"
    reach_lat = (WATER_KM + FOREIGN_KM + 50) / 111
    reach_lon = reach_lat / max(math.cos(math.radians(c.y)), 0.2)
    minx, miny, maxx, maxy = geom.bounds
    area = box(minx - reach_lon, miny - reach_lat, maxx + reach_lon, maxy + reach_lat)

    def project(g):
        return gpd.GeoSeries([g.intersection(area)], crs=4326).to_crs(local).iloc[0]

    shape = project(geom)
    land, abroad = project(us_land).simplify(WORK_M / 4), project(foreign).simplify(WORK_M)
    water = shape.buffer(WATER_KM * 1000).difference(land).difference(abroad.buffer(FOREIGN_KM * 1000))
    water = shapely.make_valid(water.simplify(WORK_M / 4))
    # Grow from the state's own shore, over water only
    region = shape.buffer(2000).intersection(water)
    for _ in range(WATER_KM // STEP_KM):
        if region.is_empty:
            return None
        region = region.buffer(STEP_KM * 1000).simplify(WORK_M).intersection(water)
    if state.STUSPS == "AK":
        # Waters past 180° would come back wrapped around the map: cut them off while still projected
        region = region.intersection(project(shapely.segmentize(ALASKA_BOX, 0.5)))
    region = fill_small_holes(region, ISLAND_FILL_KM2 * 1e6)
    tolerance = SIMPLIFY_M
    for _ in range(8):
        simple = region.simplify(tolerance).buffer(0)
        if simple.is_empty or len(shapely.get_coordinates(simple)) <= MAX_VERTICES:
            break
        tolerance *= 1.5
    if simple.is_empty:
        return None
    back = shapely.make_valid(gpd.GeoSeries([simple], crs=local).to_crs(4326).iloc[0])
    parts = [orient(p, 1.0) for p in polygons(back) if isinstance(p, Polygon) and p.area > 1e-4]
    return MultiPolygon(parts) if len(parts) > 1 else (parts[0] if parts else None)


def svg(path, state, waters, us_land, foreign):
    """A quick map: the state (dark), other land (grey), foreign land (light), its waters (blue)."""
    shape = state_shape(state)
    minx, miny, maxx, maxy = (waters or shape).union(shape).bounds
    pad = 0.5
    view = box(minx - pad, miny - pad, maxx + pad, maxy + pad)
    k = math.cos(math.radians((miny + maxy) / 2))
    scale = 900 / ((maxx - minx + 2 * pad) * k)
    height = (maxy - miny + 2 * pad) * scale

    def d(geom):
        out = []
        for p in polygons(geom.intersection(view)):
            if not isinstance(p, Polygon):
                continue
            for ring in [p.exterior, *p.interiors]:
                pts = " ".join(
                    f"{(x - minx + pad) * k * scale:.1f},{(maxy + pad - y) * scale:.1f}" for x, y in ring.coords
                )
                out.append(f"M{pts}Z")
        return " ".join(out)

    layers = [(foreign, "#e6dfcf"), (us_land, "#c8c8c8"), (shape, "#7a7a7a"), (waters, "#3b82c4")]
    body = "".join(
        f'<path d="{d(g)}" fill="{color}" fill-opacity="{0.55 if color == "#3b82c4" else 1}" '
        f'stroke="#555" stroke-width="0.3"/>'
        for g, color in layers
        if g is not None
    )
    with open(path, "w", encoding="utf-8") as f:
        f.write(
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{900 * 1:.0f}" height="{height:.0f}" '
            f'style="background:#f4f8fb"><title>{state.NAME} waters</title>{body}</svg>'
        )


# -- MAIN --------------------------------------------------
def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--preview", nargs="*", default=[], help="state codes to draw as SVG, or all")
    args = parser.parse_args()

    census_path, states = read("cb_*_us_state_500k.zip")
    states = states[~states.STUSPS.isin(TERRITORIES)].sort_values("NAME").reset_index(drop=True)
    us_land = states.union_all()
    foreign = foreign_land(us_land)
    print(f"{len(states)} states and DC from {os.path.basename(census_path)}")

    result = {}
    for i, state in states.iterrows():
        waters = state_waters(state, us_land, foreign)
        wkt = shapely.wkt.dumps(waters, rounding_precision=3) if waters else None
        # GBIF numbers GADM's states alphabetically, DC included: Alabama USA.1_1 ... Louisiana USA.19_1
        result[state.STUSPS] = {
            "name": state.NAME,
            "gadm": f"USA.{i + 1}_1",
            "waters": wkt,
            "vertices": len(shapely.get_coordinates(waters)) if waters else 0,
        }
        print(
            f"  {state.STUSPS} {state.NAME:22s} {result[state.STUSPS]['gadm']:9s} "
            f"{'no waters' if not waters else str(result[state.STUSPS]['vertices']) + ' vertices'}"
        )
        if state.STUSPS in args.preview or args.preview == ["all"]:
            svg(os.path.join(GEO_DIR, f"preview_{state.STUSPS}.svg"), state, waters, us_land, foreign)
    with open(OUT_JSON, "w", encoding="utf-8") as f:
        json.dump(result, f, indent=1)
    print(f"Wrote {OUT_JSON}")


if __name__ == "__main__":
    main()
