"""Match AVL pings to the US-9 corridor and summarise them per stop-to-stop link.
Distances in miles / feet, speeds in mph.

Each on-route ping inside the corridor box is projected onto the US-9
centreline (njt_corridor_geo.py). Pings within MAX_OFFSET_FT of the line get a
position (miles from Lakewood) and a direction from their heading relative to
the centreline bearing. Pings are then counted per stop-to-stop link (the
same links njt_corridor.py produces) by day type and period.

Reads  data/processed/njt_mar2025/avl_clean.parquet
       data/processed/njt_mar2025/corr_locs.parquet, corr_seg_agg.parquet
Writes data/processed/njt_mar2025/corr_pings.parquet       one row per matched ping
       data/processed/njt_mar2025/corr_link_pings.parquet  per link x daytype x period
       outputs/reports/njt_mar2025/corr_link_pings.csv
"""

import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from njt_common import PERIOD_KEYS, PROC, period_of  # noqa: E402
from njt_corridor_geo import BOX, FT_PER_MI, project_onto_centerline  # noqa: E402
from paths import OUTPUTS_REPORTS  # noqa: E402

REP = OUTPUTS_REPORTS / "njt_mar2025"
MAX_OFFSET_FT = 200


def log(*a):
    print(*a, flush=True)


avl = pd.read_parquet(PROC / "avl_clean.parquet",
                      columns=["ts", "vehicle", "lat", "lon", "heading", "speed_mph", "onroute", "hour", "weekend"])
n0 = len(avl)
avl = avl[(avl.onroute == 1) & avl.lat.between(BOX["lat_min"], BOX["lat_max"]) & avl.lon.between(BOX["lon_min"], BOX["lon_max"])].copy()
pos, off, brg = project_onto_centerline(avl.lat.values, avl.lon.values)
off_ft = np.round(off * FT_PER_MI)
keep = off_ft <= MAX_OFFSET_FT
avl = avl[keep].copy()
avl["pos_mi"] = pos[keep].round(3)
avl["off_ft"] = off_ft[keep]
d = ((avl.heading.astype(float).values - brg[keep] + 180) % 360) - 180
avl["dir"] = np.where(np.abs(d) <= 90, "Northbound", "Southbound")
avl["daytype"] = np.where(avl.weekend, "weekend", "weekday")
avl["period"] = period_of(avl.hour)
avl["moving"] = avl.speed_mph > 2
avl = avl[["ts", "vehicle", "lat", "lon", "pos_mi", "off_ft", "dir", "heading", "speed_mph", "moving", "hour", "daytype", "period"]]
avl.to_parquet(PROC / "corr_pings.parquet", index=False)
log(f"pings: {n0:,} total -> {len(avl):,} on the US-9 corridor within {MAX_OFFSET_FT} ft "
    f"({(avl.dir == 'Northbound').mean():.0%} northbound, {avl.moving.mean():.0%} moving)")

loc = pd.read_parquet(PROC / "corr_locs.parquet").set_index("loc_id")
links = pd.read_parquet(PROC / "corr_seg_agg.parquet")[["from_loc", "to_loc", "dir"]].drop_duplicates()
links["a"] = np.minimum(links.from_loc.map(loc.pos_mi), links.to_loc.map(loc.pos_mi))
links["b"] = np.maximum(links.from_loc.map(loc.pos_mi), links.to_loc.map(loc.pos_mi))
log(f"links: {len(links)}")

groups = {}
for dt in ("all", "weekday", "weekend"):
    for pk in ["all"] + PERIOD_KEYS:
        g = avl if dt == "all" else avl[avl.daytype == dt]
        g = g if pk == "all" else g[g.period == pk]
        for d_ in ("Northbound", "Southbound"):
            gg = g[g.dir == d_].sort_values("pos_mi")
            groups[(dt, pk, d_)] = (gg.pos_mi.values, gg.speed_mph.values, gg.moving.values, gg.vehicle.values)
rows = []
for lk in links.itertuples(index=False):
    for (dt, pk, d_), (p, spd, mv, veh) in groups.items():
        if d_ != lk.dir:
            continue
        i0, i1 = np.searchsorted(p, lk.a, "left"), np.searchsorted(p, lk.b, "right")
        n = i1 - i0
        if n < 5:
            continue
        s = spd[i0:i1]; m = mv[i0:i1]; sm = s[m & ~np.isnan(s)]
        rows.append([lk.from_loc, lk.to_loc, lk.dir, dt, pk, int(n), int(len(np.unique(veh[i0:i1]))),
                     float(np.median(sm)) if len(sm) else np.nan,
                     float(np.percentile(sm, 25)) if len(sm) else np.nan,
                     float(np.percentile(sm, 75)) if len(sm) else np.nan,
                     float(1 - m.mean())])
lp = pd.DataFrame(rows, columns=["from_loc", "to_loc", "dir", "daytype", "period", "n", "vehicles", "med_mph", "p25_mph", "p75_mph", "stopped_share"])
lp.to_parquet(PROC / "corr_link_pings.parquet", index=False)
out = lp.merge(loc[["stop_desc"]].rename(columns={"stop_desc": "from_desc"}), left_on="from_loc", right_index=True)
out = out.merge(loc[["stop_desc"]].rename(columns={"stop_desc": "to_desc"}), left_on="to_loc", right_index=True)
out.to_csv(REP / "corr_link_pings.csv", index=False)
log(f"link ping summaries: {len(lp):,} rows -> {REP / 'corr_link_pings.csv'}")
