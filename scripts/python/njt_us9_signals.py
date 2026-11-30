"""Signalised intersections along US-9 from OpenStreetMap, positioned on the
corridor reference chainage (miles along the northbound line).

Reads  data/external/us9_osm_raw.json        (njt_us9_road.py: US-9 ways and their nodes)
       data/external/us9_road.geojson        (njt_us9_road.py)
Fetch  data/external/us9_signal_ways_raw.json  ways that share a signal node with US-9
                                               (cross-street names; cached, delete to refetch)
Writes data/external/us9_signals.geojson     one point per intersection:
           sig_id, pos_mi, name (cross street), dirs ("NB", "SB" or "NB,SB"), n_nodes

OSM maps one `highway=traffic_signals` node per carriageway (often several per
junction). Nodes within MERGE_MI of each other along the road are one
intersection. A signal counts for a direction when one of its nodes sits on
that carriageway (two-way sections count for both).
"""

import json
import re
import sys
import urllib.parse
import urllib.request
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from njt_corridor_geo import FT_PER_MI, load_road  # noqa: E402
from paths import DATA_EXTERNAL  # noqa: E402

RAW = DATA_EXTERNAL / "us9_osm_raw.json"
WAYS_RAW = DATA_EXTERNAL / "us9_signal_ways_raw.json"
OUT = DATA_EXTERNAL / "us9_signals.geojson"
QUERY = ('[out:json][timeout:90];way["highway"]["ref"~"^US 9($|;)"](40.06,-74.40,40.48,-74.15);'
         'node(w)["highway"="traffic_signals"];way(bn)["highway"];out body;')
MERGE_MI = 0.06          # signal nodes closer than this along the road are one intersection (~320 ft)
MAX_OFF_FT = 120         # a signal node must sit this close to a carriageway
US9_REF = re.compile(r"(^|;)\s*US 9\s*($|;)")


def log(*a):
    print(*a, flush=True)


def fetch_ways():
    if WAYS_RAW.exists():
        return json.loads(WAYS_RAW.read_text(encoding="utf-8"))
    log("fetching cross streets at US-9 signals from Overpass ...")
    req = urllib.request.Request("https://overpass-api.de/api/interpreter",
                                 data=urllib.parse.urlencode({"data": QUERY}).encode(),
                                 headers={"User-Agent": "traffic-scripts/1.0"})
    try:
        d = json.loads(urllib.request.urlopen(req, timeout=120).read())
    except Exception as e:  # offline: signals still get positions, just no cross-street names
        log(f"  Overpass not reachable ({e!r}); signals will be named by mile only")
        return {"elements": []}
    WAYS_RAW.write_text(json.dumps(d), encoding="utf-8")
    return d


def short(name):
    """'Schibanoff Lane' -> 'Schibanoff Ln' (keeps labels compact)."""
    for a, b in (("Road", "Rd"), ("Avenue", "Ave"), ("Boulevard", "Blvd"), ("Street", "St"), ("Drive", "Dr"), ("Lane", "Ln"),
                 ("Highway", "Hwy"), ("Place", "Pl"), ("Court", "Ct"), ("Parkway", "Pkwy")):
        name = re.sub(rf"\b{a}\b", b, name)
    return name


def main():
    road = load_road()
    if road is None or not RAW.exists():
        raise SystemExit("run njt_us9_road.py first (needs us9_osm_raw.json and us9_road.geojson)")
    d = json.loads(RAW.read_text(encoding="utf-8"))
    us9_ways = [e for e in d["elements"] if e["type"] == "way" and e["tags"].get("highway") == "trunk"]
    on_us9 = {n for w in us9_ways for n in w["nodes"]}
    twoway = {n for w in us9_ways if w["tags"].get("oneway") != "yes" for n in w["nodes"]}
    sig = [e for e in d["elements"] if e["type"] == "node" and e.get("tags", {}).get("highway") == "traffic_signals" and e["id"] in on_us9]
    log(f"signal nodes on US-9 ways: {len(sig)}")

    # cross-street names per signal node (ways through the node that are not US-9 itself)
    names = {}
    for w in fetch_ways()["elements"]:
        t = w.get("tags", {})
        if w["type"] != "way" or US9_REF.search(t.get("ref", "")) or not t.get("name"):
            continue
        if t.get("highway", "").endswith("_link") or t.get("highway") in ("service", "footway", "cycleway", "path"):
            continue
        for n in w["nodes"]:
            names.setdefault(n, set()).add(short(t["name"]))

    lat = np.array([e["lat"] for e in sig]); lon = np.array([e["lon"] for e in sig])
    s = road.snap(lat, lon)
    keep = (s["off"] * FT_PER_MI <= MAX_OFF_FT) & (s["pos"] > 0.02) & (s["pos"] < road.length_mi - 0.02)
    rows = sorted(({"id": e["id"], "pos": float(p), "lat": float(la), "lon": float(lo), "cw": str(cw)}
                   for e, p, la, lo, cw, k in zip(sig, s["pos"], s["slat"], s["slon"], s["carriageway"], keep) if k), key=lambda r: r["pos"])
    groups = []
    for r in rows:
        if groups and r["pos"] - groups[-1][-1]["pos"] <= MERGE_MI:
            groups[-1].append(r)
        else:
            groups.append([r])

    feats = []
    for i, g in enumerate(groups):
        dirs = set()
        for r in g:
            dirs.update(("NB", "SB") if r["id"] in twoway else (("NB",) if r["cw"] == "Northbound" else ("SB",)))
        nm = sorted(set().union(*(names.get(r["id"], set()) for r in g)))
        pos = float(np.mean([r["pos"] for r in g]))
        feats.append({"type": "Feature",
                      "properties": {"sig_id": i, "pos_mi": round(pos, 4), "name": " / ".join(nm[:2]) if nm else f"signal at mile {pos:.1f}",
                                     "named": bool(nm), "dirs": ",".join(sorted(dirs)), "n_nodes": len(g)},
                      "geometry": {"type": "Point", "coordinates": [round(float(np.mean([r["lon"] for r in g])), 6), round(float(np.mean([r["lat"] for r in g])), 6)]}})
    OUT.write_text(json.dumps({"type": "FeatureCollection", "features": feats}), encoding="utf-8")
    gaps = np.diff([f["properties"]["pos_mi"] for f in feats])
    log(f"intersections: {len(feats)} ({sum(f['properties']['named'] for f in feats)} with a cross-street name) | "
        f"NB {sum('NB' in f['properties']['dirs'] for f in feats)}, SB {sum('SB' in f['properties']['dirs'] for f in feats)} | "
        f"median spacing {np.median(gaps):.2f} mi")
    log(f"-> {OUT} ({OUT.stat().st_size / 1024:.0f} KB)")


if __name__ == "__main__":
    main()
