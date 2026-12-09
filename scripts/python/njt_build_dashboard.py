"""Build the self-contained NJ Transit performance dashboard.

Reads  data/processed/<dataset>/{apc,avl_clean,perf_*}.parquet
       data/processed/<dataset>/corr_*.parquet            (njt_corridor*.py, optional)
       data/processed/inrix/{distributions.json,segments.geojson}  (inrix_prep.py, optional)
       data/processed/<dataset>/inrix_bus_{agg,runs}.parquet       (inrix_bus_compare.py, optional)
       data/processed/<dataset>/delay_*.parquet, delay_meta.json   (njt_delay_causes.py, optional)
       html/njt_dashboard_template.html
Writes html/njt_dashboard_<dataset>.html   (self-contained; open in a browser)

Run njt_ingest.py, njt_explore_avl.py and njt_performance.py first.
The template stays data-free in git; this script injects the JSON payload.
"""

import json
import os
import sys
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from njt_common import (DATASET, DAYTYPES, EARLY_MIN, LABEL, LATE_MIN, PERIODS, PROC, REP, SEATS,  # noqa: E402
                        attach_timepoints, load_apc, otp_summary, stop_performance)
from njt_corridor_geo import load_road  # noqa: E402
from paths import DATA_PROCESSED, HTML  # noqa: E402

TEMPLATE = HTML / "njt_dashboard_template.html"
# --shareable (or env NJT_SHAREABLE=1): build a redistribution-safe page. Skips the licensed INRIX
# comparison (its source path is the only local-path leak in the payload) and writes to a different
# filename so .gitignore keeps the full page out but allows the shareable to be committed.
SHAREABLE = ("--shareable" in sys.argv) or str(os.environ.get("NJT_SHAREABLE", "")).lower() in ("1", "true", "yes")
OUT = HTML / (f"njt_dashboard_{DATASET}_shareable.html" if SHAREABLE else f"njt_dashboard_{DATASET}.html")
GRID = 0.001  # degrees, ~360 ft north-south / ~280 ft east-west


def log(*a):
    print(*a, flush=True)


def r(x, nd=2):
    """Round for JSON, NaN -> None."""
    if x is None or (isinstance(x, float) and np.isnan(x)) or pd.isna(x):
        return None
    return round(float(x), nd)


apc = load_apc()
trips = pd.read_parquet(PROC / "perf_trips.parquet")
load = pd.read_parquet(PROC / "perf_load.parquet")
avl = pd.read_parquet(PROC / "avl_clean.parquet", columns=["ts", "lat", "lon", "speed_mph", "onroute", "vehicle", "hour", "weekend"])
log(f"apc {len(apc):,} | trips {len(trips):,} | load rows {len(load):,} | avl {len(avl):,}")

routes = (trips.groupby("route").agg(name=("route_name", "first"), trips=("trip_uid", "size"))
          .reset_index().sort_values("trips", ascending=False))

# ---------------------------------------------------------------- stops
# per route / direction / daytype / period, plus "all" levels for daytype and period,
# plus hour-of-day rows (period = "h00".."h23") so the dashboard can filter by an hour range
frames = []
for dt_keys, p_keys in (([], []), (["daytype"], []), ([], ["period"]), (["daytype"], ["period"]), ([], ["hour"]), (["daytype"], ["hour"])):
    keys = ["route", "direction", "stop_id", *dt_keys, *p_keys]
    f = attach_timepoints(stop_performance(apc, keys), keys)
    if not dt_keys:
        f["daytype"] = "all"
    if not p_keys:
        f["period"] = "all"
    elif p_keys == ["hour"]:
        f["period"] = "h" + f.pop("hour").astype(int).astype(str).str.zfill(2)
    frames.append(f)
stops = pd.concat(frames, ignore_index=True)
is_hour = stops.period.str.startswith("h")
stops = stops[((stops.n >= 5) | is_hour) & stops.lat.notna() & stops.lon.notna()]   # hour rows are summed client-side, so keep them all
stops["stop_desc"] = stops["stop_desc"].fillna("(unnamed stop)")
stop_rows = []
for s in stops.itertuples(index=False):
    stop_rows.append([int(s.route), s.direction, s.daytype, s.period, int(s.stop_id), s.stop_desc,
                      r(s.lat, 5), r(s.lon, 5), r(s.stop_seq, 0), int(s.n), int(s.boardings), int(s.alightings),
                      r(s.served_share), r(s.med_dwell_s, 0), r(s.mean_dwell_s, 1), r(s.std_dwell_s, 1), r(s.p90_dwell_s, 0), r(s.avg_load_leaving, 1),
                      r(s.p90_load_leaving, 0), bool(s.is_timepoint), int(s.n_tp), r(s.ontime), r(s.early), r(s.late), r(s.med_dev, 1)])
STOP_COLS = ["route", "direction", "daytype", "period", "stop_id", "stop_desc", "lat", "lon", "seq", "trips",
             "boardings", "alightings", "served_share", "med_dwell_s", "mean_dwell_s", "std_dwell_s", "p90_dwell_s", "avg_load", "p90_load",
             "timepoint", "n_tp", "ontime", "early", "late", "med_dev_min"]
log(f"stop rows {len(stop_rows):,}")

# ---------------------------------------------------------------- patterns (for route lines)
pat = (apc.dropna(subset=["lat", "lon"]).groupby(["route", "direction", "pattern", "stop_seq"], observed=True)
       .agg(stop_id=("stop_id", "first"), lat=("lat", "median"), lon=("lon", "median"), n=("trip_uid", "size"))
       .reset_index())
pat_trips = apc.groupby(["route", "direction", "pattern"], observed=True).trip_uid.nunique().rename("trips").reset_index()
patterns = []
for (rt, d, p), g in pat.groupby(["route", "direction", "pattern"], observed=True):
    n = int(pat_trips[(pat_trips.route == rt) & (pat_trips.direction == d) & (pat_trips.pattern == p)].trips.iloc[0])
    if n < 20:
        continue
    g = g.sort_values("stop_seq")
    patterns.append({"r": int(rt), "d": d, "p": int(p), "trips": n,
                     "pts": [[r(a, 5), r(b, 5)] for a, b in zip(g.lat, g.lon)]})
log(f"patterns {len(patterns)}")

# ---------------------------------------------------------------- load profiles
load_out = []
for (rt, d, p, dt, pk), g in load.groupby(["route", "direction", "pattern", "daytype", "trip_period"], observed=True):
    g = g.sort_values("stop_seq")
    load_out.append({"r": int(rt), "d": d, "p": int(p), "dt": dt, "pk": pk, "trips": int(g.trips.iloc[0]),
                     "rows": [[int(x.stop_seq), x.stop_desc, r(x.mean_on), r(x.mean_off), r(x.mean_load, 1), r(x.p90_load, 0)]
                              for x in g.itertuples(index=False)]})

# ---------------------------------------------------------------- OTP by hour
oh = pd.concat([otp_summary(apc, ["route", "direction", "daytype", "hour"]),
                otp_summary(apc, ["route", "direction", "hour"]).assign(daytype="all")])
otp_hour = [[int(x.route), x.direction, x.daytype, int(x.hour), int(x.n), r(x.ontime, 3), r(x.early, 3), r(x.late, 3), r(x.med_dev, 1)]
            for x in oh.itertuples(index=False)]

# ---------------------------------------------------------------- daily OTP + ridership
od = otp_summary(apc, ["service_date", "route", "direction"])
rd = (trips.groupby(["service_date", "route", "direction"], observed=True)
      .agg(trips=("trip_uid", "size"), boardings=("boardings", "sum")).reset_index())
od = od.merge(rd, on=["service_date", "route", "direction"], how="outer")
daily = [[x.service_date.strftime("%Y-%m-%d"), int(x.route), x.direction, int(x.trips or 0), int(x.boardings or 0),
          int(x.n) if pd.notna(x.n) else 0, r(x.ontime, 3), r(x.med_dev, 1)] for x in od.itertuples(index=False)]

# ---------------------------------------------------------------- trips (for filtering / download)
trip_rows = [[x.trip_uid, x.service_date.strftime("%Y-%m-%d"), int(x.route), x.direction, int(x.pattern) if pd.notna(x.pattern) else None,
              int(x.bus) if pd.notna(x.bus) else None, int(x.trip_hour) if pd.notna(x.trip_hour) else None, x.daytype, x.trip_period,
              r(x.obs_tt_min, 1) if x.tt_ok else None, r(x.sched_tt_min, 1), r(x.origin_dev_min, 1), r(x.dest_dev_min, 1),
              int(x.boardings), int(x.max_load)] for x in trips.itertuples(index=False)]
TRIP_COLS = ["trip_uid", "date", "route", "direction", "pattern", "bus", "start_hour", "daytype", "period",
             "obs_tt_min", "sched_tt_min", "origin_dev_min", "dest_dev_min", "boardings", "max_load"]

# ---------------------------------------------------------------- AVL ping grid
mv = avl[(avl.onroute == 1)].copy()
mv["glat"] = (mv.lat / GRID).round() * GRID
mv["glon"] = (mv.lon / GRID).round() * GRID
mv["moving"] = mv.speed_mph > 2
mv["period"] = pd.cut(mv.hour, bins=[0] + [p[3] for p in PERIODS], labels=[p[0] for p in PERIODS], right=False, include_lowest=True).astype("string")


def grid(df):
    g = df.groupby(["glat", "glon"], observed=True)
    out = g.agg(n=("lat", "size"), veh=("vehicle", "nunique"))
    spd = df[df.moving].groupby(["glat", "glon"], observed=True).speed_mph.median().rename("spd")
    stop_share = (~df.moving).groupby([df.glat, df.glon]).mean().rename("stopped")
    return out.join(spd).join(stop_share)


cells = {"all": grid(mv)}
for pk in [p[0] for p in PERIODS]:
    cells[pk] = grid(mv[(mv.period == pk) & ~mv.weekend])
cells["weekend"] = grid(mv[mv.weekend])
keys = list(cells)
base = cells["all"]
base = base[base.n >= 3]
ping_rows = []
for (glat, glon), row in base.iterrows():
    rec = [r(glat, 3), r(glon, 3)]
    for k in keys:
        c = cells[k]
        if (glat, glon) in c.index:
            x = c.loc[(glat, glon)]
            rec.append([int(x.n), int(x.veh), r(x.spd, 0), r(x.stopped, 2)])
        else:
            rec.append(None)
    ping_rows.append(rec)
log(f"ping grid cells {len(ping_rows):,} (grid {GRID} deg)")

# ---------------------------------------------------------------- US-9 corridor (from njt_corridor.py)
corr = {}
if (PROC / "corr_locs.parquet").exists():
    locs = pd.read_parquet(PROC / "corr_locs.parquet")
    locs = locs[locs.in_corr]
    seg_agg = pd.read_parquet(PROC / "corr_seg_agg.parquet")
    ctrips = pd.read_parquet(PROC / "corr_trips.parquet")
    prof = pd.read_parquet(PROC / "corr_profile.parquet")
    corr_len = float(locs.pos_mi.max() - locs.pos_mi.min())
    corr = {
        "length_mi": round(corr_len, 1),
        "bbox": [[float(locs.lat.min()), float(locs.lon.min())], [float(locs.lat.max()), float(locs.lon.max())]],
        "loc_cols": ["loc_id", "desc", "lat", "lon", "pos_mi", "timepoint", "on_us9"],
        "locs": [[int(x.loc_id), x.stop_desc, r(x.lat, 5), r(x.lon, 5), r(x.pos_mi, 2), bool(x.is_tp), bool(x.on_us9)] for x in locs.itertuples(index=False)],
        "seg_cols": ["from_loc", "to_loc", "dir", "route", "daytype", "period", "n", "trips", "med_s", "p25_s", "p75_s", "p90_s", "mi", "med_mph", "min_per_mi", "med_to_dwell_s"],
        "segs": [[int(x.from_loc), int(x.to_loc), x.dir, int(x.route), x.daytype, x.period, int(x.n), int(x.trips), r(x.med_s, 0), r(x.p25_s, 0),
                  r(x.p75_s, 0), r(x.p90_s, 0), r(x.mi, 3), r(x.med_mph, 1), r(x.min_per_mi, 2), r(x.med_to_dwell_s, 0)]
                 for x in seg_agg.itertuples(index=False)],
        "trip_cols": ["trip_uid", "date", "route", "direction", "dir", "daytype", "period", "start_hour", "bus", "from_desc", "to_desc", "mi",
                      "obs_min", "mph", "tp_from_desc", "tp_to_desc", "tp_mi", "tp_obs_min", "tp_sched_min", "boardings", "max_load"],
        "trips": [[x.trip_uid, x.service_date.strftime("%Y-%m-%d"), int(x.route), x.direction, x.dir, x.daytype, x.period,
                   int(x.start_hour) if pd.notna(x.start_hour) else None, int(x.bus) if pd.notna(x.bus) else None,
                   x.from_desc, x.to_desc, r(x.mi, 1), r(x.obs_min, 1), r(x.mph, 1), x.tp_from_desc, x.tp_to_desc, r(x.tp_mi, 1),
                   r(x.tp_obs_min, 1), r(x.tp_sched_min, 1), int(x.boardings), int(x.max_load)] for x in ctrips.itertuples(index=False)],
        "prof_cols": ["route", "direction", "pattern", "daytype", "period", "idx", "loc_id", "desc", "pos_mi", "n", "cum_sched", "cum_obs", "cum_p25", "cum_p75"],
        "profile": [[int(x.route), x.direction, int(x.pattern), x.daytype, x.period, int(x.idx), int(x.loc_id), x.stop_desc, r(x.pos_mi, 2), int(x.n),
                     r(x.cum_sched_min, 1), r(x.cum_obs_min, 1), r(x.cum_p25_min, 1), r(x.cum_p75_min, 1)] for x in prof.itertuples(index=False)],
    }
    # per-trip segment times (columnar, for client-side selection travel times)
    cs = pd.read_parquet(PROC / "corr_segments.parquet")
    cs = cs[cs.from_loc.isin(locs.loc_id) & cs.to_loc.isin(locs.loc_id)].copy()
    tix = cs[["trip_uid", "route", "direction", "service_date", "daytype"]].drop_duplicates("trip_uid").reset_index(drop=True)
    tix["i"] = np.arange(len(tix))
    cs = cs.merge(tix[["trip_uid", "i"]], on="trip_uid")
    corr["segtrip_cols"] = ["trip_uid", "route", "direction", "date", "daytype"]
    corr["segtrips"] = [[x.trip_uid, int(x.route), x.direction, x.service_date.strftime("%Y-%m-%d"), x.daytype] for x in tix.itertuples(index=False)]
    corr["seg_trip"] = {
        "t": cs.i.astype(int).tolist(), "f": cs.from_loc.astype(int).tolist(), "to": cs.to_loc.astype(int).tolist(),
        "s": cs.seg_s.round(0).astype(int).tolist(), "h": cs.hour.astype(int).tolist(),
        "ld": cs["load"].fillna(0).astype(int).tolist(), "dw": cs.to_dwell_s.fillna(-1).round(0).astype(int).tolist(),
    }
    # roadway geometry (from njt_us9_road.py) and snapped-ping bins along it (from njt_corridor_pings.py)
    road = load_road()
    if road is not None:
        corr["road"] = {d: [[r(la, 5), r(lo, 5), r(p, 3)] for (la, lo), p in zip(ln["latlon"], ln["ref"])] for d, ln in road.lines.items()}
        corr["road_length_mi"] = round(road.length_mi, 2)
    rb = PROC / "corr_road_bins.parquet"
    if rb.exists():
        b = pd.read_parquet(rb)
        corr["roadbin_cols"] = ["dir", "key", "pos_mi", "lat", "lon", "n", "vehicles", "med_mph", "stopped_share"]
        corr["roadbins"] = [[x.dir, x.key, r(x.bin, 2), r(x.lat, 5), r(x.lon, 5), int(x.n), int(x.veh), r(x.med_mph, 1), r(x.stopped, 2)] for x in b.itertuples(index=False)]
    else:
        corr["roadbins"] = []
    # per-run speed profiles (from njt_run_profiles.py)
    rpp = PROC / "corr_run_pings.parquet"
    if rpp.exists():
        runs = pd.read_parquet(PROC / "corr_runs.parquet")
        rp = pd.read_parquet(rpp, columns=["trip_uid", "elapsed_s", "pos_mi", "speed_mph"]).sort_values(["trip_uid", "elapsed_s"])
        rp["speed_mph"] = rp.speed_mph.fillna(0).round(0).astype(int)
        rp["p"] = (rp.pos_mi * 100).round(0).astype(int)
        rp["t"] = rp.elapsed_s.astype(int)
        grp = rp.groupby("trip_uid", sort=False)
        pts = {k: (g.p.tolist(), g.speed_mph.tolist(), g.t.tolist()) for k, g in grp}
        corr["run_cols"] = ["trip_uid", "date", "route", "direction", "dir", "bus", "daytype", "period", "start_hour", "mi", "obs_min", "n_pings", "med_moving_mph", "stopped_share"]
        corr["runs"] = []
        corr["run_pts"] = []
        for x in runs.itertuples(index=False):
            if x.trip_uid not in pts:
                continue
            corr["runs"].append([x.trip_uid, x.service_date.strftime("%Y-%m-%d"), int(x.route), x.direction, x.dir, int(x.bus), x.daytype, x.period,
                                 int(x.start_hour), r(x.mi, 1), r(x.obs_min, 1), int(x.n_pings), r(x.med_moving_mph, 1), r(x.stopped_share, 2)])
            corr["run_pts"].append(pts[x.trip_uid])
        log(f"runs embedded: {len(corr['runs']):,} with {len(rp):,} pings (pos in 0.01 mi, mph, elapsed s)")
    else:
        corr["runs"] = []; corr["run_pts"] = []
        log("corr_run_pings.parquet not found; run njt_run_profiles.py for the run-profile tab")
    # per-link AVL ping summaries (from njt_corridor_pings.py)
    lpp = PROC / "corr_link_pings.parquet"
    if lpp.exists():
        lp = pd.read_parquet(lpp)
        corr["linkping_cols"] = ["from_loc", "to_loc", "dir", "daytype", "period", "n", "vehicles", "med_mph", "p25_mph", "p75_mph", "stopped_share"]
        corr["linkpings"] = [[int(x.from_loc), int(x.to_loc), x.dir, x.daytype, x.period, int(x.n), int(x.vehicles), r(x.med_mph, 1), r(x.p25_mph, 1), r(x.p75_mph, 1), r(x.stopped_share, 3)]
                             for x in lp.itertuples(index=False)]
    else:
        corr["linkpings"] = []
        log("corr_link_pings.parquet not found; run njt_corridor_pings.py for AVL summaries per link")
    log(f"corridor: {len(corr['locs'])} locs, {len(corr['segs']):,} segment rows, {len(corr['trips']):,} traversals, {len(corr['profile']):,} profile rows, "
        f"{len(cs):,} per-trip segment records, {len(corr['linkpings']):,} link ping rows")
else:
    log("corridor tables not found; run njt_corridor.py first (dashboard corridor tab will be empty)")

# ---------------------------------------------------------------- INRIX travel times + bus comparison (inrix_prep.py, inrix_bus_compare.py)
inrix = {}
INRIX_DIR = DATA_PROCESSED / "inrix"
if (INRIX_DIR / "distributions.json").exists() and (INRIX_DIR / "segments.geojson").exists():
    dist = json.loads((INRIX_DIR / "distributions.json").read_text(encoding="utf-8"))
    geo = json.loads((INRIX_DIR / "segments.geojson").read_text(encoding="utf-8"))
    # Shareable build: strip the local filesystem path from dist.meta.source (it leaks the user's OneDrive location) and keep everything else.
    meta = dict(dist["meta"])
    if SHAREABLE:
        meta["source"] = "INRIX Travel Times (per NJ TRANSIT / INRIX agreement)"
        log("shareable build: INRIX comparison included; stripping local source path from inrix.meta.source")
    inrix = {
        "meta": meta,
        "windows": dist["windows"],
        "seg_cols": ["id", "dir", "label", "mi", "order", "pos_a", "pos_b", "pts"],
        "segs": [[f["id"], p["direction"], p["label"], r(p["length_mi"], 3), p["order"], r(p.get("pos_a"), 4), r(p.get("pos_b"), 4),
                  [[r(c[1], 5), r(c[0], 5)] for c in f["geometry"]["coordinates"]]] for f in geo["features"] for p in [f["properties"]]],
    }
    if (PROC / "inrix_bus_agg.parquet").exists():
        ba = pd.read_parquet(PROC / "inrix_bus_agg.parquet")
        inrix["bus_cols"] = ["tmc", "route", "daytype", "period", "n", "trips", "bus_med_s", "bus_p25_s", "bus_p75_s", "bus_mov_med_s", "bus_mph", "bus_mov_mph",
                             "stopped_share", "inrix_med_s", "inrix_mph", "ratio_med", "ratio_mov_med"]
        inrix["bus"] = [[x.tmc, int(x.route), x.daytype, x.period, int(x.n), int(x.trips), r(x.bus_med_s, 0), r(x.bus_p25_s, 0), r(x.bus_p75_s, 0), r(x.bus_mov_med_s, 0),
                         r(x.bus_mph, 1), r(x.bus_mov_mph, 1), r(x.stopped_share, 3), r(x.inrix_med_s, 0), r(x.inrix_mph, 1), r(x.ratio_med, 2), r(x.ratio_mov_med, 2)]
                        for x in ba.itertuples(index=False)]
        br = pd.read_parquet(PROC / "inrix_bus_runs.parquet")
        inrix["run_cols"] = ["trip_uid", "date", "route", "direction", "dir", "bus", "daytype", "dow", "period", "hour", "n_segs", "miles", "bus_s", "stopped_s", "inrix_s", "ratio", "ratio_mov"]
        inrix["runs"] = [[x.trip_uid, x.service_date.strftime("%Y-%m-%d"), int(x.route), x.direction, x.dir, int(x.bus), x.daytype, int(x.dow), x.period, int(x.hour),
                          int(x.n_segs), r(x.miles, 2), r(x.bus_s, 0), r(x.stopped_s, 0), r(x.inrix_s, 0), r(x.ratio, 3), r(x.ratio_mov, 3)] for x in br.itertuples(index=False)]
        log(f"inrix: {len(inrix['segs'])} segments, {len(dist['windows'])} date windows, {len(inrix['bus']):,} bus-comparison rows, {len(inrix['runs']):,} compared runs")
    else:
        inrix["bus"] = []; inrix["runs"] = []
        log(f"inrix: {len(inrix['segs'])} segments; no bus comparison (run inrix_bus_compare.py)")
else:
    log("inrix: data/processed/inrix not built (run inrix_prep.py); INRIX tab will be empty")

# ---------------------------------------------------------------- delay causes: stops vs signals vs between (njt_delay_causes.py)
delay = {}
if (PROC / "delay_meta.json").exists() and (PROC / "delay_bins.parquet").exists():
    delay = json.loads((PROC / "delay_meta.json").read_text(encoding="utf-8"))
    DIR_IX = {"Northbound": 0, "Southbound": 1}

    def cube(name, cols):
        """Additive table as columnar integer arrays (seconds rounded; dir 0 = NB, 1 = SB)."""
        d = pd.read_parquet(PROC / name)
        if "dir" in d:
            d["dir"] = d.dir.map(DIR_IX)
        return {short: d[col].round(0).astype(int).tolist() for short, col in cols.items()}

    delay["bins"] = cube("delay_bins.parquet", {"route": "route", "wk": "wk", "hour": "hour", "dir": "dir", "bin": "bin", "n": "n", "st": "d_stop", "sg": "d_sig", "md": "d_mid"})
    delay["sig"] = cube("delay_signals.parquet", {"route": "route", "wk": "wk", "hour": "hour", "dir": "dir", "id": "sig_id", "n": "n", "nd": "n_delayed", "sg": "d_sig"})
    delay["stp"] = cube("delay_stops.parquet", {"route": "route", "wk": "wk", "hour": "hour", "dir": "dir", "id": "loc_id", "n": "n", "nw": "n_dwell", "st": "d_stop", "dw": "apc_dwell"})
    if (PROC / "delay_tmc.parquet").exists() and inrix:
        t = pd.read_parquet(PROC / "delay_tmc.parquet")
        ids = [x[0] for x in inrix["segs"]]
        t["i"] = t.tmc.map({k: i for i, k in enumerate(ids)})
        t = t.dropna(subset=["i"])
        delay["tmc"] = {k: t[c].round(0).astype(int).tolist() for k, c in {"route": "route", "wk": "wk", "hour": "hour", "i": "i", "n": "n", "bus": "bus_s", "inx": "inrix_s",
                                                                           "ff": "inrix_ff_s", "st": "d_stop", "sg": "d_sig", "md": "d_mid"}.items()}
    delay.pop("tmc_ids", None)
    log(f"delay causes: {len(delay['bins']['n']):,} bin rows, {len(delay['signals'])} signals, {len(delay['stops'])} stop-directions, "
        f"{len(delay.get('tmc', {}).get('n', [])):,} INRIX segment rows")
else:
    log("delay causes not built (run njt_us9_signals.py and njt_delay_causes.py); the delay diagnosis tab will be empty")

payload = {
    "corridor": corr,
    "inrix": inrix,
    "delay": delay,
    "meta": {"generated": datetime.now().strftime("%Y-%m-%d %H:%M"), "dataset": DATASET, "label": LABEL,
             "date_min": trips.service_date.min().strftime("%Y-%m-%d"),
             "date_max": trips.service_date.max().strftime("%Y-%m-%d"),
             "early_min": EARLY_MIN, "late_min": LATE_MIN, "seats": SEATS,
             "avl_pings": int(len(avl)), "avl_vehicles": int(avl.vehicle.nunique()), "grid_deg": GRID},
    "periods": [["all", "All day"]] + [[p[0], p[1]] for p in PERIODS],
    "daytypes": [["all", "All days"]] + [list(d) for d in DAYTYPES],
    "routes": [{"r": int(x.route), "name": x.name, "trips": int(x.trips)} for x in routes.itertuples(index=False)],
    "stop_cols": STOP_COLS, "stops": stop_rows,
    "patterns": patterns,
    "load": load_out,
    "otp_hour": otp_hour,
    "daily": daily,
    "trip_cols": TRIP_COLS, "trips": trip_rows,
    "ping_keys": keys, "pings": ping_rows,
}
def _default(o):
    """pandas NA / numpy scalars -> JSON-safe values."""
    if o is pd.NA or (isinstance(o, float) and np.isnan(o)):
        return None
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (np.floating,)):
        return None if np.isnan(o) else float(o)
    if isinstance(o, (np.bool_,)):
        return bool(o)
    return str(o)


js = json.dumps(payload, separators=(",", ":"), allow_nan=False, default=_default)
html = TEMPLATE.read_text(encoding="utf-8")
assert "/*__DATA__*/null" in html, "template placeholder missing"
html = html.replace("/*__DATA__*/null", js, 1)
OUT.write_text(html, encoding="utf-8")
log(f"dashboard -> {OUT}  ({OUT.stat().st_size / 1e6:.1f} MB)")
