"""Snap AVL pings to the US-9 roadway and summarise them per stop-to-stop link.
Distances in miles / feet, speeds in mph.

Each on-route ping inside the corridor box is snapped to the nearer US-9
carriageway (njt_us9_road.py geometry). Pings within MAX_OFFSET_FT of the
road keep their snapped coordinates and a position on the corridor reference
chainage. Direction of travel comes from **movement along the road**: the
sign of the change in position between the previous and next ping of the
same vehicle. Where the bus is stopped the last known direction carries
forward; if a run has no movement at all the carriageway (on divided
sections) and finally the reported heading break the tie.

Reads  data/processed/njt_mar2025/avl_clean.parquet
       data/processed/njt_mar2025/corr_locs.parquet, corr_seg_agg.parquet
       data/external/us9_road.geojson (optional; centreline fallback otherwise)
Writes data/processed/njt_mar2025/corr_pings.parquet       one row per matched ping
       data/processed/njt_mar2025/corr_link_pings.parquet  per link x daytype x period
       data/processed/njt_mar2025/corr_road_bins.parquet   per direction x 0.05 mi bin x period
       outputs/reports/njt_mar2025/corr_link_pings.csv
"""

import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from njt_common import PERIOD_KEYS, PROC, period_of  # noqa: E402
from njt_corridor_geo import BOX, FT_PER_MI, load_road, snap_to_road  # noqa: E402
from paths import OUTPUTS_REPORTS  # noqa: E402

REP = OUTPUTS_REPORTS / "njt_mar2025"
MAX_OFFSET_FT = 200        # ping must be this close to the roadway
RUN_GAP_S = 120            # a longer gap starts a new movement run
MOVE_MI = 0.01             # ~50 ft: minimum along-road displacement to call a direction
BIN_MI = 0.05


def log(*a):
    print(*a, flush=True)


road = load_road()
log("road geometry:", "us9_road.geojson" if road else "NOT FOUND - using coarse centreline (run njt_us9_road.py)")

avl = pd.read_parquet(PROC / "avl_clean.parquet",
                      columns=["ts", "vehicle", "lat", "lon", "heading", "speed_mph", "onroute", "hour", "weekend"])
n0 = len(avl)
avl = avl[(avl.onroute == 1) & avl.lat.between(BOX["lat_min"], BOX["lat_max"]) & avl.lon.between(BOX["lon_min"], BOX["lon_max"])].copy()
snap = snap_to_road(avl.lat.values, avl.lon.values)
off_ft = np.round(snap["off"] * FT_PER_MI)
keep = off_ft <= MAX_OFFSET_FT
avl = avl[keep].copy()
avl["pos_mi"] = snap["pos"][keep].round(4)
avl["off_ft"] = off_ft[keep]
avl["slat"] = snap["slat"][keep].round(6)
avl["slon"] = snap["slon"][keep].round(6)
avl["carriageway"] = snap["carriageway"][keep]
brg = snap["bearing"][keep]
hd = ((avl.heading.astype(float).values - brg + 180) % 360) - 180
avl["dir_heading"] = np.where(np.abs(hd) <= 90, "Northbound", "Southbound")

# ---- direction from movement along the road
avl = avl.sort_values(["vehicle", "ts"]).reset_index(drop=True)
same_prev = avl.vehicle.eq(avl.vehicle.shift()) & ((avl.ts - avl.ts.shift()).dt.total_seconds() <= RUN_GAP_S)
same_next = avl.vehicle.eq(avl.vehicle.shift(-1)) & ((avl.ts.shift(-1) - avl.ts).dt.total_seconds() <= RUN_GAP_S)
avl["run"] = (~same_prev).cumsum()
prev_pos = avl.pos_mi.shift().where(same_prev)
next_pos = avl.pos_mi.shift(-1).where(same_next)
delta = (next_pos.fillna(avl.pos_mi) - prev_pos.fillna(avl.pos_mi))
mv_dir = pd.Series(np.where(delta > MOVE_MI, "Northbound", np.where(delta < -MOVE_MI, "Southbound", None)), index=avl.index, dtype="object")
avl["dir_motion"] = mv_dir.groupby(avl.run).transform(lambda s: s.ffill().bfill())
# runs with no movement at all: carriageway if the section is divided (carriageways differ), else heading
run_dir = avl.groupby("run").dir_motion.first()
no_move = avl.run.map(run_dir.isna())
avl["dir"] = avl.dir_motion
avl.loc[no_move, "dir"] = avl.loc[no_move, "carriageway"]
avl["dir_src"] = np.where(~no_move, "motion", "carriageway")
avl["daytype"] = np.where(avl.weekend, "weekend", "weekday")
avl["period"] = period_of(avl.hour)
avl["moving"] = avl.speed_mph > 2
agree = (avl.dir == avl.dir_heading).mean()
agree_cw = (avl.dir == avl.carriageway).mean()
avl = avl[["ts", "vehicle", "lat", "lon", "slat", "slon", "pos_mi", "off_ft", "carriageway", "dir", "dir_src", "dir_heading",
           "heading", "speed_mph", "moving", "hour", "daytype", "period", "run"]]
avl.to_parquet(PROC / "corr_pings.parquet", index=False)
log(f"pings: {n0:,} total -> {len(avl):,} within {MAX_OFFSET_FT} ft of US-9 | median offset {avl.off_ft.median():.0f} ft | "
    f"{(avl.dir == 'Northbound').mean():.0%} northbound | {avl.moving.mean():.0%} moving")
log(f"direction source: {(avl.dir_src == 'motion').mean():.1%} from motion | agrees with heading {agree:.1%}, with carriageway {agree_cw:.1%}")

# ---- per-direction bins along the road (for the dashboard's snapped-ping layer)
avl["bin"] = (avl.pos_mi / BIN_MI).round() * BIN_MI
rows = []
for dt in ("all", "weekday", "weekend"):
    for pk in ["all"] + PERIOD_KEYS:
        if dt == "weekend" and pk != "all":
            continue
        g = avl if dt == "all" else avl[avl.daytype == dt]
        g = g if pk == "all" else g[g.period == pk]
        key = "weekend" if dt == "weekend" else pk
        agg = (g.groupby(["dir", "bin"], observed=True)
               .agg(n=("ts", "size"), veh=("vehicle", "nunique"), lat=("slat", "mean"), lon=("slon", "mean"),
                    stopped=("moving", lambda s: 1 - s.mean()),
                    med_mph=("speed_mph", lambda s: s[g.loc[s.index, "moving"]].median() if g.loc[s.index, "moving"].any() else np.nan))
               .reset_index())
        agg["key"] = key
        rows.append(agg)
bins = pd.concat(rows, ignore_index=True)
bins = bins[bins.n >= 5]
bins.to_parquet(PROC / "corr_road_bins.parquet", index=False)
log(f"road bins: {len(bins):,} rows")

# ---- per-link summaries (links whose both ends are on US-9 only)
loc = pd.read_parquet(PROC / "corr_locs.parquet").set_index("loc_id")
links = pd.read_parquet(PROC / "corr_seg_agg.parquet")[["from_loc", "to_loc", "dir"]].drop_duplicates()
links["on_us9"] = links.from_loc.map(loc.on_us9) & links.to_loc.map(loc.on_us9)
links["a"] = np.minimum(links.from_loc.map(loc.pos_mi), links.to_loc.map(loc.pos_mi))
links["b"] = np.maximum(links.from_loc.map(loc.pos_mi), links.to_loc.map(loc.pos_mi))
log(f"links: {len(links)} ({int(links.on_us9.sum())} with both ends on US-9)")
groups = {}
for dt in ("all", "weekday", "weekend"):
    for pk in ["all"] + PERIOD_KEYS:
        g = avl if dt == "all" else avl[avl.daytype == dt]
        g = g if pk == "all" else g[g.period == pk]
        for d_ in ("Northbound", "Southbound"):
            gg = g[g.dir == d_].sort_values("pos_mi")
            groups[(dt, pk, d_)] = (gg.pos_mi.values, gg.speed_mph.values, gg.moving.values, gg.vehicle.values)
out_rows = []
for lk in links[links.on_us9].itertuples(index=False):
    for (dt, pk, d_), (p, spd, mv, veh) in groups.items():
        if d_ != lk.dir:
            continue
        i0, i1 = np.searchsorted(p, lk.a, "left"), np.searchsorted(p, lk.b, "right")
        n = i1 - i0
        if n < 5:
            continue
        s = spd[i0:i1]; m = mv[i0:i1]; sm = s[m & ~np.isnan(s)]
        out_rows.append([lk.from_loc, lk.to_loc, lk.dir, dt, pk, int(n), int(len(np.unique(veh[i0:i1]))),
                         float(np.median(sm)) if len(sm) else np.nan,
                         float(np.percentile(sm, 25)) if len(sm) else np.nan,
                         float(np.percentile(sm, 75)) if len(sm) else np.nan,
                         float(1 - m.mean())])
lp = pd.DataFrame(out_rows, columns=["from_loc", "to_loc", "dir", "daytype", "period", "n", "vehicles", "med_mph", "p25_mph", "p75_mph", "stopped_share"])
lp.to_parquet(PROC / "corr_link_pings.parquet", index=False)
out = lp.merge(loc[["stop_desc"]].rename(columns={"stop_desc": "from_desc"}), left_on="from_loc", right_index=True)
out = out.merge(loc[["stop_desc"]].rename(columns={"stop_desc": "to_desc"}), left_on="to_loc", right_index=True)
out.to_csv(REP / "corr_link_pings.csv", index=False)
log(f"link ping summaries: {len(lp):,} rows -> {REP / 'corr_link_pings.csv'}")
