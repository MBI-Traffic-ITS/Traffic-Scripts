"""US-9 corridor geometry shared by the corridor scripts. All distances in miles.

Two geometries:
  * US9_CENTERLINE - a coarse polyline through the route 139 timepoints. Used
    to order OpenStreetMap nodes and as a fallback if the road file is absent.
  * the roadway     - data/external/us9_road.geojson from njt_us9_road.py:
    real northbound / southbound carriageways with a per-vertex reference
    chainage ("ref_mi", measured along the northbound line).

`project_onto_centerline(lat, lon)` positions anything on the reference
chainage (road-based when available). `snap_to_road(lat, lon)` additionally
returns the snapped coordinates and which carriageway was nearer.
"""

import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from paths import DATA_EXTERNAL  # noqa: E402

MI_PER_KM = 0.621371
FT_PER_MI = 5280.0
ROAD_FILE = DATA_EXTERNAL / "us9_road.geojson"

US9_CENTERLINE = [
    (40.09101, -74.21257),   # Lakewood Bus Terminal
    (40.15518, -74.22972),   # Aldrich Rd
    (40.18549, -74.24956),   # West Farms Rd
    (40.19654, -74.25331),   # Howell garage
    (40.21029, -74.25847),   # Strickland Rd P&R
    (40.22141, -74.26719),   # Adelphia Rd
    (40.24551, -74.28229),   # Freehold Mall (Rt 33)
    (40.27450, -74.29415),   # Schibanoff Rd
    (40.31309, -74.30426),   # Gordon's Corner
    (40.33885, -74.30703),   # Union Hill Rd
    (40.36438, -74.30490),   # Texas Rd
    (40.39547, -74.30723),   # Ticetown Rd
    (40.41615, -74.30489),   # Jake Brown Rd
    (40.43492, -74.30161),   # Perrine Rd
    (40.44622, -74.29946),   # Old Bridge Park & Ride
]
BOX = dict(lat_min=40.08, lat_max=40.46, lon_min=-74.36, lon_max=-74.18)
LAT0, LON0 = 40.27, -74.27
KX = 111.32 * np.cos(np.radians(LAT0)) * MI_PER_KM   # miles per degree longitude
KY = 110.57 * MI_PER_KM                              # miles per degree latitude


def to_xy(lat, lon):
    """Local equirectangular projection to miles east / north of (LAT0, LON0)."""
    return (np.asarray(lon, float) - LON0) * KX, (np.asarray(lat, float) - LAT0) * KY


def from_xy(x, y):
    return y / KY + LAT0, x / KX + LON0


def _project(px, py, cx, cy):
    """Project points onto a polyline (xy, miles).

    Returns (segment index, t in [0,1] along that segment, distance,
    chainage along the polyline) as arrays.
    """
    px, py = np.asarray(px, float), np.asarray(py, float)
    seg_len = np.hypot(np.diff(cx), np.diff(cy))
    cum = np.concatenate([[0], np.cumsum(seg_len)])
    best_d = np.full(px.shape, np.inf)
    best_i = np.zeros(px.shape, dtype=int)
    best_t = np.zeros(px.shape)
    for i in range(len(cx) - 1):
        if seg_len[i] == 0:
            continue
        dx, dy = cx[i + 1] - cx[i], cy[i + 1] - cy[i]
        t = np.clip(((px - cx[i]) * dx + (py - cy[i]) * dy) / (seg_len[i] ** 2), 0, 1)
        d = np.hypot(px - (cx[i] + t * dx), py - (cy[i] + t * dy))
        better = d < best_d
        best_d = np.where(better, d, best_d)
        best_i = np.where(better, i, best_i)
        best_t = np.where(better, t, best_t)
    along = cum[best_i] + best_t * seg_len[best_i]
    return best_i, best_t, best_d, along


def simplify_line(latlon, tol_mi=0.004):
    """Douglas-Peucker simplification of an (n,2) lat/lon array."""
    pts = np.asarray(latlon, float)
    x, y = to_xy(pts[:, 0], pts[:, 1])
    xy = np.column_stack([x, y])

    def rec(i, j):
        if j <= i + 1:
            return [i]
        a, b = xy[i], xy[j]
        ab = b - a
        L = np.hypot(*ab) or 1e-9
        rel = xy[i + 1:j] - a
        d = np.abs(ab[0] * rel[:, 1] - ab[1] * rel[:, 0]) / L
        k = int(np.argmax(d))
        if d[k] > tol_mi:
            return rec(i, i + 1 + k) + rec(i + 1 + k, j)
        return [i]
    idx = rec(0, len(xy) - 1) + [len(xy) - 1]
    return pts[idx]


class Road:
    """Northbound / southbound carriageway polylines with reference chainage."""

    def __init__(self, gj):
        self.lines = {}
        for f in gj["features"]:
            coords = np.array(f["geometry"]["coordinates"])[:, ::-1]  # lon,lat -> lat,lon
            x, y = to_xy(coords[:, 0], coords[:, 1])
            self.lines[f["properties"]["dir"]] = dict(latlon=coords, x=x, y=y, ref=np.array(f["properties"]["ref_mi"], float))
        self.ref = self.lines["Northbound"]
        self.length_mi = float(self.ref["ref"][-1])

    def bearing_at(self, line, idx):
        x, y = line["x"], line["y"]
        return (np.degrees(np.arctan2(x[idx + 1] - x[idx], y[idx + 1] - y[idx])) + 360) % 360

    def snap(self, lat, lon):
        """Snap points to the nearer carriageway.

        Returns dict of arrays: pos (reference chainage, mi), off (mi),
        carriageway ('Northbound'/'Southbound'), slat, slon, bearing (deg,
        of the carriageway in its direction of travel).
        """
        px, py = to_xy(lat, lon)
        res = {}
        for dd, ln in self.lines.items():
            i, t, d, _ = _project(px, py, ln["x"], ln["y"])
            pos = ln["ref"][i] + t * (ln["ref"][np.minimum(i + 1, len(ln["ref"]) - 1)] - ln["ref"][i])
            sx = ln["x"][i] + t * (ln["x"][np.minimum(i + 1, len(ln["x"]) - 1)] - ln["x"][i])
            sy = ln["y"][i] + t * (ln["y"][np.minimum(i + 1, len(ln["y"]) - 1)] - ln["y"][i])
            b = self.bearing_at(ln, np.minimum(i, len(ln["x"]) - 2))
            res[dd] = (d, pos, sx, sy, b)
        nb, sb = res["Northbound"], res["Southbound"]
        use_sb = sb[0] < nb[0]
        d = np.where(use_sb, sb[0], nb[0]); pos = np.where(use_sb, sb[1], nb[1])
        sx = np.where(use_sb, sb[2], nb[2]); sy = np.where(use_sb, sb[3], nb[3])
        bearing = np.where(use_sb, sb[4], nb[4])
        slat, slon = from_xy(sx, sy)
        return dict(pos=pos, off=d, carriageway=np.where(use_sb, "Southbound", "Northbound"), slat=slat, slon=slon, bearing=bearing)


_ROAD = None


def load_road():
    """Road geometry from us9_road.geojson, or None if it has not been built."""
    global _ROAD
    if _ROAD is None and ROAD_FILE.exists():
        _ROAD = Road(json.loads(ROAD_FILE.read_text(encoding="utf-8")))
    return _ROAD


def project_onto_centerline(lat, lon):
    """(pos_mi on the reference chainage, offset_mi, bearing_deg).

    Uses the northbound roadway line when us9_road.geojson exists, otherwise
    the coarse timepoint centreline.
    """
    road = load_road()
    if road is not None:
        ln = road.ref
        px, py = to_xy(lat, lon)
        i, t, d, _ = _project(px, py, ln["x"], ln["y"])
        pos = ln["ref"][i] + t * (ln["ref"][np.minimum(i + 1, len(ln["ref"]) - 1)] - ln["ref"][i])
        return pos, d, road.bearing_at(ln, np.minimum(i, len(ln["x"]) - 2))
    px, py = to_xy(lat, lon)
    cx, cy = to_xy([p[0] for p in US9_CENTERLINE], [p[1] for p in US9_CENTERLINE])
    i, t, d, along = _project(px, py, cx, cy)
    bearings = (np.degrees(np.arctan2(np.diff(cx), np.diff(cy))) + 360) % 360
    return along, d, bearings[i]


def snap_to_road(lat, lon):
    """Snap to the nearer carriageway; falls back to the centreline projection."""
    road = load_road()
    if road is not None:
        return road.snap(lat, lon)
    pos, off, brg = project_onto_centerline(lat, lon)
    return dict(pos=pos, off=off, carriageway=np.full(np.shape(pos), "Northbound"), slat=np.asarray(lat, float), slon=np.asarray(lon, float), bearing=brg)


def haversine_mi(la1, lo1, la2, lo2):
    la1, lo1, la2, lo2 = map(np.radians, (la1, lo1, la2, lo2))
    a = np.sin((la2 - la1) / 2) ** 2 + np.cos(la1) * np.cos(la2) * np.sin((lo2 - lo1) / 2) ** 2
    return 2 * 3958.8 * np.arcsin(np.sqrt(a))
