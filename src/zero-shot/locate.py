"""Which regulatory jurisdiction a point is in, from jurisdictions.geojson (jurisdictions.py).

This file is in two places, src/zero-shot/locate.py and src/location-service/locate.py: keep them
identical (zero-shot builds the boundaries and evaluates with it; location-service locates anglers).
location-service's tests/test_location_service.py checks that they match.

Self-contained (shapely only), so location-service can copy this file and load the same
jurisdictions.geojson as the classifier's release:

    from locate import Locator
    Locator("jurisdictions.geojson").locate(27.98, -83.60)
    -> {"jurisdiction": "Federal - Gulf", "kind": "federal", "nearest_state": "Florida"}

    kind        jurisdiction
    state       the state (its land or state waters, or its part of the Great Lakes)
    federal     a council region ("Federal - Gulf", ...), with the nearest state, whose rules apply on
                landing
    none        outside US jurisdiction (or a US territory): "none", no location prior

    Locator(...).nearby(27.98, -83.0, radius_km=3) -> ["Federal - Gulf", "Florida"]
    (every state and federal region within the GPS's uncertainty, for the angler to choose between)
"""

# -- IMPORTS ----------------------------------------------
import json
import math

import shapely
import shapely.affinity
from shapely.geometry import Point, shape
from shapely.ops import nearest_points
from shapely.strtree import STRtree


# -- LOCATOR --------------------------------------------------
class Locator:
    def __init__(self, path):
        with open(path, encoding="utf-8") as f:
            features = json.load(f)["features"]
        self.properties = [f["properties"] for f in features]
        self.geometries = [shape(f["geometry"]) for f in features]
        for geom in self.geometries:
            shapely.prepare(geom)
        self.tree = STRtree(self.geometries)
        self.by_name = {p["name"]: g for p, g in zip(self.properties, self.geometries)}
        self.names = sorted(p["name"] for p in self.properties if p["kind"] in ("state", "federal"))

    def _distance_km(self, point, name):
        """Rough distance to a jurisdiction's nearest edge (degrees scaled by latitude)."""
        geom = self.by_name[name]
        nearest = nearest_points(point, geom)[1]
        dx = (nearest.x - point.x) * math.cos(math.radians(point.y))
        return math.hypot(dx, nearest.y - point.y) * 111.0

    def nearest(self, point, names):
        return min(names, key=lambda name: self._distance_km(point, name))

    def locate(self, lat, lon):
        point = Point(lon, lat)
        hits = [self.properties[i] for i in self.tree.query(point, predicate="intersects")]
        states = [p["name"] for p in hits if p["kind"] == "state"]
        if states:                      # on a shared border: the one the point is deepest inside
            name = states[0] if len(states) == 1 else max(
                states, key=lambda s: self.by_name[s].boundary.distance(point))
            return {"jurisdiction": name, "kind": "state", "nearest_state": name}
        federal = [p for p in hits if p["kind"] == "federal"]
        if federal:
            region = federal[0]
            return {"jurisdiction": region["name"], "kind": "federal",
                    "nearest_state": self.nearest(point, region["states"])}
        lake = [p for p in hits if p["kind"] == "lake"]
        if lake:
            state = self.nearest(point, lake[0]["states"])
            if self._distance_km(point, state) < self._distance_km(point, "Canada"):
                return {"jurisdiction": state, "kind": "state", "nearest_state": state}
        return {"jurisdiction": "none", "kind": "none", "nearest_state": None}

    def nearby(self, lat, lon, radius_km):
        """The states and federal regions within radius_km of the point (a circle, roughly: degrees
        scaled by latitude), e.g. both sides of the 3 or 9 nm line when the GPS is uncertain."""
        if radius_km <= 0:
            return []
        dlat = radius_km / 111.0
        dlon = dlat / max(math.cos(math.radians(lat)), 0.05)
        circle = shapely.affinity.scale(Point(lon, lat).buffer(1.0, 32), dlon, dlat)
        hits = [self.properties[i] for i in self.tree.query(circle, predicate="intersects")]
        return sorted({p["name"] for p in hits if p["kind"] in ("state", "federal")})
