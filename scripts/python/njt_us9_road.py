"""Build the US-9 roadway geometry (northbound and southbound carriageways)
from OpenStreetMap for the Lakewood -> Old Bridge corridor.

Fetches ways tagged highway=trunk with ref "US 9" from the Overpass API,
assigns each way to a direction (oneway ways by their node order, two-way
ways to both), orders the nodes along the corridor, and writes:

    data/external/us9_osm_raw.json    raw Overpass response (cached; delete to refetch)
    data/external/us9_road.geojson    two LineStrings (Northbound, Southbound) with a
                                      per-vertex "ref_mi" chainage measured along the
                                      northbound line (the corridor reference)

The reference chainage is what every other script uses as "miles from
Lakewood": stops, pings and links are all positioned on it.
"""

import json
import sys
import urllib.parse
import urllib.request
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from njt_corridor_geo import (FT_PER_MI, US9_CENTERLINE, _project, simplify_line, to_xy)  # noqa: E402
from paths import DATA_EXTERNAL  # noqa: E402

RAW = DATA_EXTERNAL / "us9_osm_raw.json"
OUT = DATA_EXTERNAL / "us9_road.geojson"
QUERY = '[out:json][timeout:90];way["highway"]["ref"~"^US 9($|;)"](40.06,-74.40,40.48,-74.15);(._;>;);out body;'
# clip the road to the corridor: from just south of Lakewood Bus Terminal to just north of Old Bridge P&R
LAKEWOOD = (40.09101, -74.21257)
OLD_BRIDGE = (40.44622, -74.29946)
MARGIN_MI = 0.3
DEDUPE_FT = 15


def log(*a):
    print(*a, flush=True)


def fetch():
    if RAW.exists():
        return json.loads(RAW.read_text(encoding="utf-8"))
    log("fetching US-9 ways from Overpass ...")
    req = urllib.request.Request("https://overpass-api.de/api/interpreter",
                                 data=urllib.parse.urlencode({"data": QUERY}).encode(),
                                 headers={"User-Agent": "traffic-scripts/1.0"})
    d = json.loads(urllib.request.urlopen(req, timeout=120).read())
    RAW.parent.mkdir(parents=True, exist_ok=True)
    RAW.write_text(json.dumps(d), encoding="utf-8")
    return d


MAX_OFF_MI = 0.45          # OSM nodes farther than this from the timepoint centreline are not the mainline
MAX_JUMP_MI = 0.35         # chaining never jumps farther than this between consecutive vertices
LOOKAHEAD = 60


def rough(lat, lon):
    """Chainage and offset relative to the timepoint centreline (ordering / clipping only)."""
    cx, cy = to_xy([p[0] for p in US9_CENTERLINE], [p[1] for p in US9_CENTERLINE])
    px, py = to_xy(lat, lon)
    _, _, off, along = _project(px, py, cx, cy)
    return along, off


def chain(points):
    """Greedy chaining: walk south -> north choosing, among the next LOOKAHEAD
    points by rough chainage, the spatially nearest unused one within
    MAX_JUMP_MI. Points on parallel pieces / branches are skipped."""
    pts = sorted(points)                      # by rough pos
    pos = np.array([p[0] for p in pts]); x, y = to_xy([p[1] for p in pts], [p[2] for p in pts])
    used = np.zeros(len(pts), bool)
    cur = 0; used[0] = True; order = [0]
    while True:
        cand = [j for j in range(cur + 1, min(len(pts), cur + LOOKAHEAD)) if not used[j] and pos[j] >= pos[cur] - 0.02]
        if not cand:
            break
        dist = np.hypot(x[cand] - x[cur], y[cand] - y[cur])
        k = int(np.argmin(dist))
        if dist[k] > MAX_JUMP_MI:
            # nothing reachable nearby: skip forward to the first candidate that is (rare gaps)
            far = [(j, dd) for j, dd in zip(cand, dist) if dd <= 2 * MAX_JUMP_MI]
            if not far:
                break
            k = cand.index(min(far, key=lambda t: t[1])[0])
        cur = cand[k]; used[cur] = True; order.append(cur)
    return np.array([[pts[i][1], pts[i][2]] for i in order]), int(len(pts) - len(order))


def main():
    d = fetch()
    nodes = {e["id"]: (e["lat"], e["lon"]) for e in d["elements"] if e["type"] == "node"}
    ways = [e for e in d["elements"] if e["type"] == "way" and e["tags"].get("highway") == "trunk"]
    lo = rough(*LAKEWOOD)[0] - MARGIN_MI
    hi = rough(*OLD_BRIDGE)[0] + MARGIN_MI
    pts = {"Northbound": [], "Southbound": []}
    for w in ways:
        coords = np.array([nodes[n] for n in w["nodes"] if n in nodes])
        if len(coords) < 2:
            continue
        pos, off = rough(coords[:, 0], coords[:, 1])
        if w["tags"].get("oneway") == "yes":
            dirs = ["Northbound"] if pos[-1] >= pos[0] else ["Southbound"]
        else:
            dirs = ["Northbound", "Southbound"]
        for dd in dirs:
            for (la, lo_), p, o in zip(coords, pos, off):
                if lo <= p <= hi and o <= MAX_OFF_MI:
                    pts[dd].append((p, la, lo_))
    lines = {}
    for dd, arr in pts.items():
        line, skipped = chain(arr)
        # drop near-duplicate vertices, then simplify
        keep = [0]
        for i in range(1, len(line)):
            px, py = to_xy(line[i, 0], line[i, 1]); qx, qy = to_xy(line[keep[-1], 0], line[keep[-1], 1])
            if np.hypot(px - qx, py - qy) * FT_PER_MI >= DEDUPE_FT:
                keep.append(i)
        line = simplify_line(line[keep], tol_mi=0.004)
        x, y = to_xy(line[:, 0], line[:, 1]); step = np.hypot(np.diff(x), np.diff(y))
        lines[dd] = line
        log(f"{dd}: {len(arr)} nodes -> chained {len(arr) - skipped} (skipped {skipped}) -> {len(line)} vertices, "
            f"length {step.sum():.2f} mi, max step {step.max():.2f} mi")

    # reference chainage = along the northbound line; southbound vertices projected onto it
    nb = lines["Northbound"]
    nx, ny = to_xy(nb[:, 0], nb[:, 1])
    seg = np.hypot(np.diff(nx), np.diff(ny))
    nb_ref = np.concatenate([[0], np.cumsum(seg)])
    sb = lines["Southbound"]
    sx, sy = to_xy(sb[:, 0], sb[:, 1])
    _, _, _, sb_ref = _project(sx, sy, nx, ny)
    sb_ref = np.maximum.accumulate(sb_ref)  # keep monotonic
    log(f"reference length {nb_ref[-1]:.2f} mi (NB line); SB line spans ref {sb_ref.min():.2f}-{sb_ref.max():.2f} mi")

    gj = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"dir": "Northbound", "ref_mi": [round(float(v), 4) for v in nb_ref]},
         "geometry": {"type": "LineString", "coordinates": [[round(float(lo_), 6), round(float(la), 6)] for la, lo_ in nb]}},
        {"type": "Feature", "properties": {"dir": "Southbound", "ref_mi": [round(float(v), 4) for v in sb_ref]},
         "geometry": {"type": "LineString", "coordinates": [[round(float(lo_), 6), round(float(la), 6)] for la, lo_ in sb]}},
    ]}
    OUT.write_text(json.dumps(gj), encoding="utf-8")
    log(f"-> {OUT} ({OUT.stat().st_size / 1024:.0f} KB)")


if __name__ == "__main__":
    main()
