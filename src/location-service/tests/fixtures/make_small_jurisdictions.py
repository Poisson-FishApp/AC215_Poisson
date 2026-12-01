"""Build tests/fixtures/jurisdictions_small.geojson: a 384 KB copy of the release's jurisdictions.geojson
(10 MB, from DVC / GCS), so the tests and CI run without GCP access.

Drops islands and holes under ~10 km² (0.001 square degrees), simplifies the outlines to ~1 km
(0.01 degrees) and rounds coordinates to 3 decimals. Every known point in the tests lands in the same
jurisdiction as with the full file. Rebuild after the boundaries change:

    uv run python tests/fixtures/make_small_jurisdictions.py ../zero-shot/geo/jurisdictions.geojson
"""

import json
import os
import sys

from shapely.geometry import MultiPolygon, Polygon, mapping, shape

TOLERANCE = 0.01  # degrees
MIN_AREA = 0.001  # square degrees
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "jurisdictions_small.geojson")


def rounded(obj):
    if isinstance(obj, float):
        return round(obj, 3)
    if isinstance(obj, (list, tuple)):
        return [rounded(x) for x in obj]
    if isinstance(obj, dict):
        return {k: rounded(v) for k, v in obj.items()}
    return obj


def main(src):
    with open(src, encoding="utf-8") as f:
        data = json.load(f)
    for feature in data["features"]:
        geometry = shape(feature["geometry"])
        parts = list(geometry.geoms) if geometry.geom_type == "MultiPolygon" else [geometry]
        kept = [p for p in parts if p.area >= MIN_AREA] or [max(parts, key=lambda p: p.area)]
        kept = [Polygon(p.exterior, [h for h in p.interiors if Polygon(h).area >= MIN_AREA]) for p in kept]
        geometry = MultiPolygon(kept) if len(kept) > 1 else kept[0]
        feature["geometry"] = mapping(geometry.simplify(TOLERANCE, preserve_topology=True))
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(rounded(data), f, separators=(",", ":"))
    print(f"wrote {OUT} ({os.path.getsize(OUT):,} bytes)")


if __name__ == "__main__":
    main(sys.argv[1])
