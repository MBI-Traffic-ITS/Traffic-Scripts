"""Prepare INRIX travel-time data for the interactive map, the dashboard tab and
the bus comparison, and build the stand-alone page.

Reads   INRIX/Travel Times/*.csv            (licensed INRIX export, git-ignored)
          - readings: tmc_code, measurement_tstamp, speed, reference_speed,
            travel_time_minutes, confidence_score, cvalue   (INRIX TMC schema)
            or xd_id, timestamp, travel_time_sec, speed_mph, confidence (XD schema)
          - TMC_Identification.csv (segment metadata with start / end points).
            TMCs that have readings but no metadata row (the export only
            describes one direction) are derived: their length is implied by
            the readings (speed x travel time), and they are chained along the
            opposite carriageway in location order, anchored at the
            intersections the described direction gives. INRIX convention:
            `+X` is the roadway piece arriving at location X in the positive
            (north / east) direction, `PX` the intersection piece at X; `-X`
            and `NX` the same for the negative direction.
          - segments.geojson, if present, is used as the geometry instead
        data/external/us9_road.geojson      (optional; segments are sliced from
                                             the carriageway of their direction)
        data/processed/<dataset>/corr_runs.parquet (optional; gives the "bus
                                             data window" date range)
        html/inrix_tt_map_template.html     (data-free page, versioned)

Writes  data/processed/inrix/segments.geojson   (id, road_name, direction, length_mi,
                                                 label, order, pos_a, pos_b, carriageway)
        data/processed/inrix/readings.parquet   (id, ts, tt_sec, spd; for inrix_bus_compare.py)
        data/processed/inrix/distributions.json
        html/inrix_tt_map.html                  (self-contained; open in a browser)

    python scripts/python/inrix_prep.py                # licensed data
    python scripts/python/inrix_prep.py --sample       # synthetic data from inrix_make_sample.py
    python scripts/python/inrix_prep.py --src path/to/folder

Per date window ("all" = every date in the export, "bus" = the dates of the
NJT dataset's corridor runs), segment and day type (all / weekday / weekend /
mon .. sun) the 96 fifteen-minute bins get n, p5, p25, p50, p75, p95, mean
travel time (seconds) and mean speed. Free-flow = 5th percentile of every
reading of the segment in the window; planning-time index = p95 / free-flow.
INRIX's own reference_speed is carried as a second reference where available.
"""

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from njt_corridor_geo import _project, haversine_mi, load_road, to_xy  # noqa: E402
from paths import DATA_PROCESSED, DATA_RAW, HTML, REPO_ROOT  # noqa: E402

DEFAULT_SRC = REPO_ROOT / "INRIX" / "Travel Times"
SAMPLE_SRC = DATA_RAW / "inrix_sample"
OUT = DATA_PROCESSED / "inrix"
TEMPLATE = HTML / "inrix_tt_map_template.html"
PAGE = HTML / "inrix_tt_map.html"
DOW = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
DAYTYPES = ("all", "weekday", "weekend") + DOW
DAYTYPE_LABELS = {"all": "All days", "weekday": "Weekdays", "weekend": "Weekends", "mon": "Mondays", "tue": "Tuesdays", "wed": "Wednesdays",
                  "thu": "Thursdays", "fri": "Fridays", "sat": "Saturdays", "sun": "Sundays"}
STATS = ("n", "p5", "p25", "p50", "p75", "p95", "mean", "spd")
SNAP_MAX_MI = 0.15          # endpoint farther than this from its carriageway -> straight-line geometry
TMC_TWIN = {"+": "-", "-": "+", "P": "N", "N": "P"}
OPPOSITE = {"SOUTHBOUND": "NORTHBOUND", "NORTHBOUND": "SOUTHBOUND", "EASTBOUND": "WESTBOUND", "WESTBOUND": "EASTBOUND"}


def log(*a):
    print(*a, flush=True)


# ------------------------------------------------------------------ readings
def read_readings(src: Path) -> pd.DataFrame:
    files = [f for f in src.glob("*.csv") if "identification" not in f.name.lower()]
    if not files:
        raise SystemExit(f"no readings CSV in {src}")
    parts = []
    for f in files:
        df = pd.read_csv(f)
        cols = set(df.columns)
        if "tmc_code" in cols:                       # INRIX TMC export
            df = pd.DataFrame({"id": df["tmc_code"].astype(str), "ts": pd.to_datetime(df["measurement_tstamp"]),
                               "tt_sec": df["travel_time_minutes"] * 60.0, "spd": df["speed"],
                               "ref_spd": df.get("reference_speed"), "conf": df.get("confidence_score"), "cvalue": df.get("cvalue")})
        elif "xd_id" in cols:                         # XD schema from the spec
            df = pd.DataFrame({"id": df["xd_id"].astype(str), "ts": pd.to_datetime(df["timestamp"]), "tt_sec": df["travel_time_sec"],
                               "spd": df["speed_mph"], "ref_spd": np.nan, "conf": df.get("confidence"), "cvalue": np.nan})
        else:
            raise SystemExit(f"{f.name}: unknown columns {sorted(cols)}")
        parts.append(df)
        log(f"readings: {f.name} {len(df):,} rows")
    df = pd.concat(parts, ignore_index=True).dropna(subset=["tt_sec"])
    df = df[df.tt_sec > 0].copy()
    df["bin"] = (df.ts.dt.hour * 4 + df.ts.dt.minute // 15).astype(np.int16)
    df["dow"] = df.ts.dt.dayofweek.astype(np.int8)          # 0 = Monday
    df["weekend"] = df.dow >= 5
    return df


def implied_lengths(df: pd.DataFrame) -> dict:
    """Segment length in miles implied by each reading (speed x travel time), median per segment."""
    ok = df.spd.notna() & (df.spd > 0)
    mi = (df.spd[ok] * df.tt_sec[ok] / 3600).groupby(df.id[ok]).median()
    return {k: float(v) for k, v in mi.items()}


# ------------------------------------------------------------------ geometry
def read_segments(src: Path, ids: set, implied: dict | None = None) -> list:
    """GeoJSON features with properties id, road_name, direction, length_mi, label, order, pos_a, pos_b, carriageway."""
    gj = src / "segments.geojson"
    if gj.exists():
        feats = json.loads(gj.read_text(encoding="utf-8"))["features"]
        out = []
        for f in feats:
            p = f["properties"]
            sid = str(p.get("xd_id", p.get("id", p.get("tmc"))))
            if sid not in ids:
                continue
            out.append({"type": "Feature", "id": sid, "geometry": f["geometry"],
                        "properties": {"id": sid, "road_name": p.get("road_name", p.get("road", "")), "direction": p.get("direction", ""),
                                       "length_mi": float(p.get("length_mi", p.get("miles", 0)) or 0), "label": p.get("intersection", ""), "order": p.get("road_order", 0),
                                       "pos_a": None, "pos_b": None, "carriageway": None, "derived": False}})
        log(f"geometry: {gj.name} ({len(out)} features)")
        return out
    meta_files = [f for f in src.glob("*.csv") if "identification" in f.name.lower()]
    if not meta_files:
        raise SystemExit(f"no segments.geojson or TMC_Identification.csv in {src}")
    m = pd.read_csv(meta_files[0], dtype={"tmc": str}, encoding="utf-8-sig")
    m = m[m.tmc.isin(ids)].copy()
    road = load_road()
    snapped = 0
    feats = []
    for r in m.itertuples(index=False):
        coords, pos_a, pos_b, cw = None, None, None, None
        if road is not None:
            res = slice_road(road, str(r.direction), r.start_latitude, r.start_longitude, r.end_latitude, r.end_longitude)
            if res is not None:
                coords, pos_a, pos_b, cw = res
                snapped += 1
        if coords is None:
            coords = [[r.start_longitude, r.start_latitude], [r.end_longitude, r.end_latitude]]
        feats.append({"type": "Feature", "id": r.tmc, "geometry": {"type": "LineString", "coordinates": coords},
                      "properties": {"id": r.tmc, "road_name": str(r.road), "direction": str(r.direction).title(), "length_mi": float(r.miles),
                                     "label": str(r.intersection), "order": float(r.road_order) if pd.notna(r.road_order) else 0,
                                     "pos_a": pos_a, "pos_b": pos_b, "carriageway": cw, "derived": False}})
    log(f"geometry: {len(feats)} segments from {meta_files[0].name}; {snapped} follow the roadway, {len(feats) - snapped} straight lines")
    missing = sorted(ids - set(m.tmc))
    if missing:
        feats += derive_opposite(m, feats, missing, implied or {}, road)
    still = sorted(ids - {f["id"] for f in feats})
    if still:
        log(f"geometry: {len(still)} segments with readings but no metadata, dropped: {', '.join(still)}")
    return feats


def _point_at(ln, pos):
    """[lon, lat] on a carriageway line at reference chainage pos."""
    ref = ln["ref"]
    i = int(np.clip(np.searchsorted(ref, pos, "right") - 1, 0, len(ref) - 2))
    t = 0.0 if ref[i + 1] == ref[i] else float(np.clip((pos - ref[i]) / (ref[i + 1] - ref[i]), 0, 1))
    lat = ln["latlon"][i, 0] + t * (ln["latlon"][i + 1, 0] - ln["latlon"][i, 0])
    lon = ln["latlon"][i, 1] + t * (ln["latlon"][i + 1, 1] - ln["latlon"][i, 1])
    return [float(lon), float(lat)]


def slice_by_pos(road, line_name, pa, pb):
    """Carriageway polyline from chainage pa to pb (in that order), as [lon, lat] pairs."""
    ln = road.lines[line_name]
    lo, hi = min(pa, pb), max(pa, pb)
    inside = [(float(ln["ref"][i]), [float(ln["latlon"][i][1]), float(ln["latlon"][i][0])]) for i in range(len(ln["ref"])) if lo < ln["ref"][i] < hi]
    pts = [(pa, _point_at(ln, pa))] + inside + [(pb, _point_at(ln, pb))]
    pts.sort(key=lambda x: x[0], reverse=pa > pb)
    return [p[1] for p in pts]


def derive_opposite(m: pd.DataFrame, feats: list, missing: list, implied: dict, road) -> list:
    """Segments of the direction the export does not describe, placed along the other carriageway.

    Pieces are chained in location order with their implied lengths; the chain is rescaled between
    anchors (the intersection pieces the described direction gives) so it cannot drift. Needs the
    roadway geometry; without it the segments are mirrored from their twins as straight lines.
    """
    known = {f["id"]: f for f in feats}
    by_loc = {}                                  # location code -> {label, order}
    for r in m.itertuples(index=False):
        loc = r.tmc[4:]
        o = float(r.road_order) if pd.notna(r.road_order) else 0
        if loc not in by_loc or o < by_loc[loc]["order"]:
            by_loc[loc] = {"label": str(r.intersection), "order": o, "road": str(r.road), "direction": str(r.direction).upper()}
    desc_dir = m.direction.astype(str).str.upper().mode().iat[0]
    new_dir = OPPOSITE.get(desc_dir, desc_dir)
    desc_pos = desc_dir in ("NORTHBOUND", "EASTBOUND")      # described direction is INRIX "positive"?
    new_internal, new_external = ("-", "N") if desc_pos else ("+", "P")
    todo = [s for s in missing if len(s) > 4 and s[3] in (new_internal, new_external)]
    if not todo:
        return []
    line_name = "Northbound" if new_dir in ("NORTHBOUND", "EASTBOUND") else "Southbound"
    if road is None or line_name not in road.lines or not implied:
        out = []
        for sid in todo:                          # fallback: straight line mirrored from the twin
            twin = known.get(sid[:3] + TMC_TWIN[sid[3]] + sid[4:])
            if twin is None:
                continue
            c = twin["geometry"]["coordinates"]
            p = twin["properties"]
            out.append({"type": "Feature", "id": sid, "geometry": {"type": "LineString", "coordinates": [c[-1], c[0]]},
                        "properties": {**p, "id": sid, "direction": new_dir.title(), "length_mi": implied.get(sid, p["length_mi"]), "order": -p["order"],
                                       "pos_a": None, "pos_b": None, "carriageway": None, "derived": True}})
        log(f"geometry: {len(out)} {new_dir.lower()} segments mirrored from their twins as straight lines (no roadway geometry)")
        return out
    # location order along the new direction: the described direction's road_order reversed
    locs = sorted(by_loc, key=lambda k: by_loc[k]["order"], reverse=True)
    extra = sorted({s[4:] for s in todo} - set(by_loc))   # locations only the new direction has (beyond the described extent)
    locs += extra
    # chain of pieces: at each location, the roadway piece arriving at it, then the intersection piece
    ids = set(todo)
    chain = []
    for loc in locs:
        for kind in (new_internal, new_external):
            sid = m.tmc.iat[0][:3] + kind + loc
            if sid in ids and sid in implied:
                chain.append((sid, loc, kind, implied[sid]))
    # anchors: an intersection piece of the new direction ends where the described direction's intersection piece begins
    # (the far end of the intersection in the new direction of travel)
    desc_external = "P" if desc_pos else "N"
    anchors = {}
    for sid, loc, kind, _ in chain:
        if kind != new_external:
            continue
        tw = known.get(sid[:3] + desc_external + loc)
        if tw is not None and tw["properties"].get("pos_a") is not None:
            anchors[sid] = tw["properties"]["pos_a"]
    pos_known = [f["properties"][k] for f in feats for k in ("pos_a", "pos_b") if f["properties"].get(k) is not None]
    start = min(pos_known) if line_name == "Northbound" else max(pos_known)
    sign = 1 if line_name == "Northbound" else -1
    # positions: chain raw lengths, rescale each stretch between anchors to fit
    raw = [start]
    for _, _, _, L in chain:
        raw.append(raw[-1] + sign * L)
    bounds = list(raw)
    last_i, last_pos = 0, start
    for i, (sid, _, _, _) in enumerate(chain, start=1):
        if sid in anchors:
            span_raw = raw[i] - raw[last_i]
            scale = (anchors[sid] - last_pos) / span_raw if span_raw else 1
            for j in range(last_i + 1, i + 1):
                bounds[j] = last_pos + (raw[j] - raw[last_i]) * scale
            last_i, last_pos = i, anchors[sid]
    for j in range(last_i + 1, len(bounds)):
        bounds[j] = last_pos + (raw[j] - raw[last_i])
    out = []
    for i, (sid, loc, kind, L) in enumerate(chain):
        pa, pb = round(bounds[i], 4), round(bounds[i + 1], 4)
        info = by_loc.get(loc, {"label": f"beyond {by_loc[locs[len(by_loc) - 1]]['label']}" if by_loc else "", "order": 0, "road": str(m.road.iat[0])})
        out.append({"type": "Feature", "id": sid, "geometry": {"type": "LineString", "coordinates": slice_by_pos(road, line_name, pa, pb)},
                    "properties": {"id": sid, "road_name": info["road"], "direction": new_dir.title(), "length_mi": round(L, 6), "label": info["label"],
                                   "order": -info["order"] if info["order"] else 0, "pos_a": pa, "pos_b": pb, "carriageway": line_name, "derived": True}})
    drift = [abs(bounds[i] - raw[i]) for i in range(len(raw))]
    log(f"geometry: {len(out)} {new_dir.lower()} segments derived from implied lengths along the {line_name} carriageway, "
        f"{len(anchors)} intersection anchors, max rescale shift {max(drift):.2f} mi; chain {bounds[0]:.2f} -> {bounds[-1]:.2f} mi")
    return out


def _snap_line(road, line_name, lats, lons):
    """Project points onto one named carriageway: (chainage, offset mi, snapped [lon, lat] pairs)."""
    ln = road.lines[line_name]
    px, py = to_xy(np.asarray(lats, float), np.asarray(lons, float))
    i, t, d, _ = _project(px, py, ln["x"], ln["y"])
    j = np.minimum(i + 1, len(ln["ref"]) - 1)
    pos = ln["ref"][i] + t * (ln["ref"][j] - ln["ref"][i])
    lat = ln["latlon"][i, 0] + t * (ln["latlon"][j, 0] - ln["latlon"][i, 0])
    lon = ln["latlon"][i, 1] + t * (ln["latlon"][j, 1] - ln["latlon"][i, 1])
    return pos, d, [[float(a), float(b)] for a, b in zip(lon, lat)]


def slice_road(road, direction, lat_a, lon_a, lat_b, lon_b):
    """Piece of the direction's carriageway between the snapped endpoints.

    Returns (coords as [lon, lat] pairs from start to end, pos_a, pos_b, carriageway) or None
    when an endpoint is too far from the road. Positions are miles on the corridor reference
    chainage (northbound line), so pos_b < pos_a for southbound segments.
    """
    d = direction.upper()
    line_name = "Northbound" if d in ("NORTHBOUND", "EASTBOUND") else "Southbound" if d in ("SOUTHBOUND", "WESTBOUND") else None
    if line_name is None or line_name not in road.lines:
        return None
    pos, off, snapped = _snap_line(road, line_name, [lat_a, lat_b], [lon_a, lon_b])
    if max(off) > SNAP_MAX_MI:
        return None
    pa, pb = float(pos[0]), float(pos[1])
    lo, hi = min(pa, pb), max(pa, pb)
    if hi - lo < 0.003:
        return None
    ln = road.lines[line_name]
    ref, latlon = ln["ref"], ln["latlon"]
    inside = [(float(ref[i]), [float(latlon[i][1]), float(latlon[i][0])]) for i in range(len(ref)) if lo < ref[i] < hi]
    pts = [(pa, snapped[0])] + inside + [(pb, snapped[1])]
    pts.sort(key=lambda x: x[0], reverse=pa > pb)       # from the segment's start to its end
    return [p[1] for p in pts], round(pa, 4), round(pb, 4), line_name


# ------------------------------------------------------------ distributions
def _summary(tt, spd, ff):
    if not len(tt):
        return {"n": 0, "p50": None, "p95": None, "pti": None, "spd": None}
    return {"n": int(len(tt)), "p50": round(float(np.median(tt)), 1), "p95": round(float(np.percentile(tt, 95)), 1),
            "pti": round(float(np.percentile(tt, 95)) / ff, 3) if ff > 0 else None,
            "spd": round(float(np.nanmean(spd)), 1) if len(spd) and not np.all(np.isnan(spd)) else None}


def distributions(df: pd.DataFrame) -> dict:
    qs = [0.05, 0.25, 0.5, 0.75, 0.95]
    segs = {}
    for sid, g in df.groupby("id", sort=True):
        tt = g.tt_sec.to_numpy()
        ff = float(np.percentile(tt, 5))
        ref_spd = float(g.ref_spd.dropna().median()) if g.ref_spd.notna().any() else None
        rec = {"ff": round(ff, 1), "p50": round(float(np.median(tt)), 1), "p95": round(float(np.percentile(tt, 95)), 1),
               "pti": round(float(np.percentile(tt, 95)) / ff, 3) if ff > 0 else None, "n": int(len(tt)),
               "spd_mean": round(float(g.spd.mean()), 1) if g.spd.notna().any() else None, "ref_spd": round(ref_spd, 1) if ref_spd else None,
               "conf_mean": round(float(g.conf.mean()), 1) if g.conf.notna().any() else None,
               "date_min": g.ts.min().strftime("%Y-%m-%d"), "date_max": g.ts.max().strftime("%Y-%m-%d"), "d": {}, "s": {}}
        for dt in DAYTYPES:
            if dt == "all":
                h = g
            elif dt in ("weekday", "weekend"):
                h = g[g.weekend == (dt == "weekend")]
            else:
                h = g[g.dow == DOW.index(dt)]
            arrs = {k: [None] * 96 for k in STATS}
            rec["s"][dt] = _summary(h.tt_sec.to_numpy(), h.spd.to_numpy(float), ff)
            if len(h):
                gb = h.groupby("bin")
                q = gb.tt_sec.quantile(qs).unstack()
                mean = gb.tt_sec.mean(); n = gb.size(); spd = gb.spd.mean()
                for b in q.index:
                    b = int(b)
                    arrs["n"][b] = int(n[b])
                    for qq, k in zip(qs, ("p5", "p25", "p50", "p75", "p95")):
                        arrs[k][b] = round(float(q.loc[b, qq]), 1)
                    arrs["mean"][b] = round(float(mean[b]), 1)
                    arrs["spd"][b] = round(float(spd[b]), 1) if pd.notna(spd[b]) else None
            rec["d"][dt] = [arrs[k] for k in STATS]
        segs[sid] = rec
    return segs


def bus_window():
    """Date range of the NJT dataset's corridor runs (None if not built)."""
    try:
        from njt_common import DATASET, LABEL, PROC  # dataset folders resolve on import
    except Exception:
        return None
    f = PROC / "corr_runs.parquet"
    if not f.exists():
        return None
    d = pd.read_parquet(f, columns=["service_date"]).service_date
    return {"key": "bus", "dataset": DATASET, "label": f"Bus data window ({LABEL})", "date_min": d.min().normalize(), "date_max": d.max().normalize()}


# ------------------------------------------------------------------ main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", type=Path, default=None, help="folder with the INRIX CSVs (default: INRIX/Travel Times)")
    ap.add_argument("--sample", action="store_true", help="use data/raw/inrix_sample (from inrix_make_sample.py)")
    ap.add_argument("--out-page", type=Path, default=PAGE)
    args = ap.parse_args()
    src = SAMPLE_SRC if args.sample else (args.src or DEFAULT_SRC)
    t0 = time.time()
    OUT.mkdir(parents=True, exist_ok=True)

    df = read_readings(src)
    ids = set(df.id.unique())
    feats = read_segments(src, ids, implied_lengths(df))
    have_geo = {f["id"] for f in feats}
    df = df[df.id.isin(have_geo)]
    log(f"readings kept {len(df):,} rows, {df.id.nunique()} segments with geometry, {df.ts.min()} -> {df.ts.max()}")
    df[["id", "ts", "tt_sec", "spd"]].to_parquet(OUT / "readings.parquet", index=False)

    windows = [{"key": "all", "label": "All INRIX dates", "date_min": df.ts.min().normalize(), "date_max": df.ts.max().normalize()}]
    bw = bus_window()
    if bw and df.ts.between(bw["date_min"], bw["date_max"] + pd.Timedelta(days=1)).any() and not (bw["date_min"] <= windows[0]["date_min"] and bw["date_max"] >= windows[0]["date_max"]):
        windows.append(bw)
    out_windows = {}
    for w in windows:
        sub = df[(df.ts >= w["date_min"]) & (df.ts < w["date_max"] + pd.Timedelta(days=1))]
        segs = distributions(sub)
        out_windows[w["key"]] = {"label": f"{w['label']} ({w['date_min']:%Y-%m-%d} to {w['date_max']:%Y-%m-%d})", "date_min": f"{w['date_min']:%Y-%m-%d}",
                                 "date_max": f"{w['date_max']:%Y-%m-%d}", "n_rows": int(len(sub)), "days": int(sub.ts.dt.normalize().nunique()),
                                 "weekday_days": int(sub[~sub.weekend].ts.dt.normalize().nunique()), "weekend_days": int(sub[sub.weekend].ts.dt.normalize().nunique()),
                                 "segments": segs}
        log(f"window {w['key']}: {len(sub):,} readings, {out_windows[w['key']]['days']} days, {len(segs)} segments")

    base = out_windows["all"]["segments"]
    for f in feats:                      # convenience properties for the map
        s = base.get(f["id"], {})
        f["properties"].update({"ff": s.get("ff"), "pti": s.get("pti"), "n": s.get("n")})
        if not f["properties"]["length_mi"]:
            c = f["geometry"]["coordinates"]
            f["properties"]["length_mi"] = round(sum(haversine_mi(c[i][1], c[i][0], c[i + 1][1], c[i + 1][0]) for i in range(len(c) - 1)), 3)
    geo = {"type": "FeatureCollection", "features": feats}
    dist = {"meta": {"source": str(src), "generated": time.strftime("%Y-%m-%d %H:%M"), "date_min": f"{windows[0]['date_min']:%Y-%m-%d}",
                     "date_max": f"{windows[0]['date_max']:%Y-%m-%d}", "n_rows": int(len(df)), "n_segments": len(base), "bins": 96,
                     "daytypes": list(DAYTYPES), "daytype_labels": DAYTYPE_LABELS, "stats": list(STATS),
                     "windows": [[w["key"], out_windows[w["key"]]["label"]] for w in windows],
                     "weekday_days": out_windows["all"]["weekday_days"], "weekend_days": out_windows["all"]["weekend_days"]},
            "windows": out_windows}
    (OUT / "segments.geojson").write_text(json.dumps(geo, separators=(",", ":")), encoding="utf-8")
    (OUT / "distributions.json").write_text(json.dumps(dist, separators=(",", ":")), encoding="utf-8")
    log(f"-> {OUT / 'segments.geojson'}, {OUT / 'distributions.json'}, {OUT / 'readings.parquet'}")

    html = TEMPLATE.read_text(encoding="utf-8")
    assert "/*__DATA__*/null" in html, "template placeholder missing"
    payload = json.dumps({"geo": geo, "dist": dist}, separators=(",", ":"))
    args.out_page.write_text(html.replace("/*__DATA__*/null", payload, 1), encoding="utf-8")
    log(f"page -> {args.out_page} ({args.out_page.stat().st_size / 1e6:.1f} MB) in {time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()
