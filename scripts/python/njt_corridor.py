"""US-9 corridor travel times (Lakewood Bus Terminal -> Old Bridge Park & Ride).
All distances in miles, speeds in mph.

Builds, from the APC stop events:
  * corridor locations   - physical stops within MAX_OFFSET_MI of the US-9
                           centreline, with a position (miles) along it
  * stop-to-stop segments - dep at one location -> arr at the next, per trip
  * corridor trips       - each trip's traversal of the corridor: first / last
                           corridor stop, miles covered, observed and scheduled time
  * timepoint profiles   - cumulative scheduled vs observed time along the
                           corridor timepoint chain per route / direction

Reads  data/processed/njt_mar2025/apc.parquet
Writes data/processed/njt_mar2025/corr_{locs,segments,seg_agg,trips,profile}.parquet
       outputs/reports/njt_mar2025/corr_*.csv
       outputs/figures/njt_mar2025/corr_*.png
"""

import sys
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.collections import LineCollection

sys.path.insert(0, str(Path(__file__).resolve().parent))
import viz_style as vs  # noqa: E402
from njt_common import PERIOD_KEYS, PERIOD_LABELS, PROC, load_apc, period_of  # noqa: E402
from njt_corridor_geo import haversine_mi, load_road, project_onto_centerline  # noqa: E402
from paths import OUTPUTS_FIGURES, OUTPUTS_REPORTS  # noqa: E402

vs.apply()
FIG = OUTPUTS_FIGURES / "njt_mar2025"
REP = OUTPUTS_REPORTS / "njt_mar2025"
FIG.mkdir(parents=True, exist_ok=True)
REP.mkdir(parents=True, exist_ok=True)

MAX_OFFSET_MI = 1.5      # stops farther from the centreline are not "corridor"
ON_ROAD_FT = 300         # stops within this distance of the roadway count as "on US-9"
MIN_TRIP_MI = 2.0        # keep corridor traversals of at least this length
CORRIDOR_ROUTES = [139, 64, 67, 130, 132, 136, 63]


def log(*a):
    print(*a, flush=True)


# --------------------------------------------------------------- locations
apc = load_apc()
apc = apc[apc.route.isin(CORRIDOR_ROUTES) & apc.lat.notna() & apc.lon.notna()].copy()
apc["loc_key"] = apc.lat.round(4).astype(str) + "," + apc.lon.round(4).astype(str)
loc = (apc.groupby("loc_key").agg(lat=("lat", "median"), lon=("lon", "median"), n=("trip_uid", "size"),
                                  is_tp=("is_timepoint", "any")).reset_index())
names = apc.dropna(subset=["stop_desc"]).groupby(["loc_key", "stop_desc"]).size().reset_index(name="k")
names["real"] = names.stop_desc.str.contains(" ")
names = names.sort_values(["loc_key", "real", "k"], ascending=[True, False, False]).drop_duplicates("loc_key")
loc = loc.merge(names[["loc_key", "stop_desc"]], on="loc_key", how="left")
loc["stop_desc"] = loc["stop_desc"].fillna("(unnamed)")
loc["pos_mi"], loc["off_mi"], _ = project_onto_centerline(loc.lat, loc.lon)
loc["in_corr"] = loc.off_mi <= MAX_OFFSET_MI
# stops physically on US-9 (within ON_ROAD_FT of the roadway) vs. on a detour (Freehold Center loop etc.)
loc["road_ft"] = (loc.off_mi * 5280).round(0)
loc["on_us9"] = loc.road_ft <= ON_ROAD_FT
log("road geometry:", "us9_road.geojson" if load_road() else "coarse centreline (run njt_us9_road.py for the real roadway)")
loc = loc.sort_values("pos_mi").reset_index(drop=True)
loc["loc_id"] = np.arange(len(loc))
corr_len = loc[loc.in_corr].pos_mi.max() - loc[loc.in_corr].pos_mi.min()
log(f"locations {len(loc)} | in corridor {int(loc.in_corr.sum())} (on US-9 {int((loc.in_corr & loc.on_us9).sum())}) | corridor length {corr_len:.1f} mi")
loc[loc.in_corr].to_csv(REP / "corr_locations.csv", index=False)
loc.to_parquet(PROC / "corr_locs.parquet", index=False)
apc = apc.merge(loc[["loc_key", "loc_id", "pos_mi", "in_corr"]], on="loc_key", how="left")

# ------------------------------------------------------------------ visits
apc = apc.sort_values(["trip_uid", "stop_seq"]).reset_index(drop=True)
new_visit = (apc.loc_id != apc.groupby("trip_uid").loc_id.shift()) | (apc.trip_uid != apc.trip_uid.shift())
apc["visit"] = new_visit.cumsum()
vis = (apc.groupby("visit")
       .agg(trip_uid=("trip_uid", "first"), route=("route", "first"), direction=("direction", "first"),
            pattern=("pattern", "first"), service_date=("service_date", "first"), daytype=("daytype", "first"),
            bus=("bus", "first"), stop_seq=("stop_seq", "min"), loc_id=("loc_id", "first"),
            pos_mi=("pos_mi", "first"), in_corr=("in_corr", "first"), lat=("lat", "first"), lon=("lon", "first"),
            arr=("arr_time_sec", "min"), dep=("dep_time_sec", "max"), sched=("sched_time_sec", "first"),
            is_tp=("is_timepoint", "any"), boardings=("boardings", "sum"), alightings=("alightings", "sum"),
            load=("load", "last"))
       .reset_index())
vis["dwell_s"] = vis.dep - vis.arr

# ---------------------------------------------------------------- segments
nxt = vis.groupby("trip_uid").shift(-1)
seg = vis[["trip_uid", "route", "direction", "pattern", "service_date", "daytype", "loc_id", "pos_mi", "in_corr",
           "lat", "lon", "dep", "load", "stop_seq"]].rename(columns={"loc_id": "from_loc", "pos_mi": "from_pos"})
seg["to_loc"], seg["to_pos"], seg["to_in"] = nxt["loc_id"], nxt["pos_mi"], nxt["in_corr"]
seg["to_lat"], seg["to_lon"], seg["arr_to"] = nxt["lat"], nxt["lon"], nxt["arr"]
seg["to_dwell_s"] = nxt["dwell_s"]
seg = seg[seg.in_corr & seg.to_in.fillna(False).astype(bool)].copy()
seg["seg_s"] = seg.arr_to - seg.dep
seg["seg_mi"] = haversine_mi(seg.lat, seg.lon, seg.to_lat, seg.to_lon)
seg["nb"] = seg.to_pos > seg.from_pos
seg = seg[(seg.seg_s > 0) & (seg.seg_s < 3600) & (seg.from_loc != seg.to_loc) & (seg.seg_mi > 0.03)].copy()
seg["mph"] = seg.seg_mi / (seg.seg_s / 3600)
seg = seg[seg.mph < 80]
seg["hour"] = (seg.dep // 3600) % 24
seg["period"] = period_of(seg.hour)
seg["dir"] = np.where(seg.nb, "Northbound", "Southbound")
seg[["trip_uid", "route", "direction", "dir", "pattern", "service_date", "daytype", "period", "hour", "from_loc", "to_loc",
     "from_pos", "to_pos", "seg_s", "seg_mi", "mph", "load", "to_dwell_s"]].to_parquet(PROC / "corr_segments.parquet", index=False)
log(f"corridor segments {len(seg):,} | median {seg.seg_s.median():.0f} s over {seg.seg_mi.median():.2f} mi "
    f"| median speed {seg.mph.median():.1f} mph")


def agg_segments(df, keys):
    g = df.groupby(keys, observed=True)
    out = g.agg(n=("seg_s", "size"), med_s=("seg_s", "median"), p25_s=("seg_s", lambda s: s.quantile(.25)),
                p75_s=("seg_s", lambda s: s.quantile(.75)), p90_s=("seg_s", lambda s: s.quantile(.90)),
                mi=("seg_mi", "median"), med_mph=("mph", "median"), trips=("trip_uid", "nunique"),
                med_to_dwell_s=("to_dwell_s", "median")).reset_index()
    return out[out.n >= 5]


base_keys = ["from_loc", "to_loc", "dir"]
parts = []
for rk in ([], ["route"]):
    for dk in ([], ["daytype"]):
        for pk in ([], ["period"]):
            a = agg_segments(seg, base_keys + rk + dk + pk)
            if not rk:
                a["route"] = 0
            if not dk:
                a["daytype"] = "all"
            if not pk:
                a["period"] = "all"
            parts.append(a)
seg_agg = pd.concat(parts, ignore_index=True)
seg_agg["min_per_mi"] = seg_agg.med_s / 60 / seg_agg.mi
seg_agg = seg_agg.merge(loc[["loc_id", "stop_desc", "pos_mi"]].rename(columns={"loc_id": "from_loc", "stop_desc": "from_desc", "pos_mi": "from_pos"}), on="from_loc")
seg_agg = seg_agg.merge(loc[["loc_id", "stop_desc", "pos_mi"]].rename(columns={"loc_id": "to_loc", "stop_desc": "to_desc", "pos_mi": "to_pos"}), on="to_loc")
seg_agg.to_parquet(PROC / "corr_seg_agg.parquet", index=False)
seg_agg[(seg_agg.route == 0)].to_csv(REP / "corr_segment_times.csv", index=False)
log(f"segment aggregates {len(seg_agg):,} rows")

# ----------------------------------------------------------- corridor trips
cv = vis[vis.in_corr].sort_values(["trip_uid", "stop_seq"])
first = cv.dropna(subset=["dep"]).groupby("trip_uid").first()
last = cv.dropna(subset=["arr"]).groupby("trip_uid").last()
tpv = cv[cv.is_tp & cv.sched.notna()]
first_tp = tpv.groupby("trip_uid").first()
last_tp = tpv.groupby("trip_uid").last()
lp = loc.set_index("loc_id")
trips = pd.DataFrame({
    "route": first.route, "direction": first.direction, "pattern": first.pattern, "service_date": first.service_date,
    "daytype": first.daytype, "bus": first.bus,
    "from_loc": first.loc_id, "to_loc": last.loc_id, "from_pos": first.pos_mi, "to_pos": last.pos_mi,
    "dep_first": first.dep, "arr_last": last.arr,
    "n_stops": cv.groupby("trip_uid").size(), "n_tp": tpv.groupby("trip_uid").size(),
    "tp_from_loc": first_tp.loc_id, "tp_to_loc": last_tp.loc_id,
    "tp_dep_first": first_tp.dep, "tp_arr_last": last_tp.arr,
    "tp_sched_first": first_tp.sched, "tp_sched_last": last_tp.sched,
    "boardings": cv.groupby("trip_uid").boardings.sum(), "max_load": cv.groupby("trip_uid").load.max(),
}).reset_index()
trips["mi"] = (trips.to_pos - trips.from_pos).abs()
trips["dir"] = np.where(trips.to_pos > trips.from_pos, "Northbound", "Southbound")
trips["obs_min"] = (trips.arr_last - trips.dep_first) / 60
trips["mph"] = trips.mi / (trips.obs_min / 60)
trips["tp_obs_min"] = (trips.tp_arr_last - trips.tp_dep_first) / 60
trips["tp_sched_min"] = (trips.tp_sched_last - trips.tp_sched_first) / 60
trips["tp_mi"] = (trips.tp_to_loc.map(lp.pos_mi) - trips.tp_from_loc.map(lp.pos_mi)).abs()
trips["start_hour"] = (trips.dep_first // 3600) % 24
trips["period"] = period_of(trips.start_hour)
trips = trips[(trips.mi >= MIN_TRIP_MI) & trips.obs_min.between(1, 240)].copy()
trips.loc[trips.n_tp < 2, ["tp_obs_min", "tp_sched_min", "tp_mi"]] = np.nan
for c in ("from_loc", "to_loc", "tp_from_loc", "tp_to_loc"):
    trips[c.replace("loc", "desc")] = trips[c].map(lp.stop_desc)
trips.to_parquet(PROC / "corr_trips.parquet", index=False)
trips.to_csv(REP / "corr_trips.csv", index=False)
full = trips[trips.mi >= 0.75 * corr_len]
log(f"corridor traversals {len(trips):,} (>= {MIN_TRIP_MI} mi) | near-full (>= 75% of corridor) {len(full):,}")
log("\n=== Near-full traversals, weekday, by direction and period ===")
s = (full[full.daytype == "weekday"].groupby(["dir", "period"], observed=True)
     .agg(trips=("trip_uid", "size"), mi=("mi", "median"), obs_min=("obs_min", "median"),
          p90_min=("obs_min", lambda x: x.quantile(.9)), mph=("mph", "median"),
          tp_sched_min=("tp_sched_min", "median"), tp_obs_min=("tp_obs_min", "median")).reset_index())
s["obs_over_sched"] = s.tp_obs_min / s.tp_sched_min
log(s.round(1).to_string(index=False))
s.to_csv(REP / "corr_summary_by_period.csv", index=False)

# --------------------------------------------------------- timepoint profiles
tpv = vis[vis.in_corr & vis.is_tp & vis.sched.notna()].sort_values(["trip_uid", "stop_seq"])
nxt = tpv.groupby("trip_uid").shift(-1)
tps = tpv[["trip_uid", "route", "direction", "pattern", "daytype", "loc_id", "pos_mi", "dep", "sched"]].rename(columns={"loc_id": "from_loc"})
tps["to_loc"], tps["arr_to"], tps["sched_to"], tps["to_pos"] = nxt["loc_id"], nxt["arr"], nxt["sched"], nxt["pos_mi"]
tps = tps.dropna(subset=["to_loc"])
tps["obs_s"] = tps.arr_to - tps.dep
tps["sched_s"] = tps.sched_to - tps.sched
tps["hour"] = (tps.dep // 3600) % 24
tps["period"] = period_of(tps.hour)
tps = tps[(tps.obs_s > 0) & (tps.obs_s < 5400) & (tps.sched_s > 0)]
prof_rows = []
for (rt, d), g in tps.groupby(["route", "direction"], observed=True):
    pat = g.groupby("pattern").trip_uid.nunique().idxmax()
    gp = g[g.pattern == pat]
    chain = gp.groupby(["from_loc", "to_loc"]).size().reset_index(name="k")
    order = gp.sort_values("dep").groupby("trip_uid").first().from_loc.mode()
    if order.empty:
        continue
    cur, links, seen = int(order.iloc[0]), [], {int(order.iloc[0])}
    while True:
        cand = chain[chain.from_loc == cur].sort_values("k", ascending=False)
        if cand.empty:
            break
        nx = int(cand.iloc[0].to_loc)
        if nx in seen:
            break
        links.append((cur, nx)); seen.add(nx); cur = nx
    if not links:
        continue
    for dt in ("all", "weekday", "weekend"):
        for pk in ["all"] + PERIOD_KEYS:
            sub = gp if dt == "all" else gp[gp.daytype == dt]
            sub = sub if pk == "all" else sub[sub.period == pk]
            cum_s = cum_o = cum_25 = cum_75 = 0.0
            fl = lp.loc[links[0][0]]
            prof_rows.append([rt, d, int(pat), dt, pk, 0, int(links[0][0]), fl.stop_desc, round(fl.pos_mi, 2), 0, 0, 0, 0, 0])
            for i, (a, b) in enumerate(links, 1):
                x = sub[(sub.from_loc == a) & (sub.to_loc == b)]
                if len(x) < 5:
                    break
                cum_s += x.sched_s.median(); cum_o += x.obs_s.median()
                cum_25 += x.obs_s.quantile(.25); cum_75 += x.obs_s.quantile(.75)
                bl = lp.loc[b]
                prof_rows.append([rt, d, int(pat), dt, pk, i, int(b), bl.stop_desc, round(bl.pos_mi, 2), len(x),
                                  round(cum_s / 60, 2), round(cum_o / 60, 2), round(cum_25 / 60, 2), round(cum_75 / 60, 2)])
prof = pd.DataFrame(prof_rows, columns=["route", "direction", "pattern", "daytype", "period", "idx", "loc_id", "stop_desc",
                                        "pos_mi", "n", "cum_sched_min", "cum_obs_min", "cum_p25_min", "cum_p75_min"])
prof.to_parquet(PROC / "corr_profile.parquet", index=False)
prof.to_csv(REP / "corr_timepoint_profile.csv", index=False)
log(f"profile rows {len(prof):,}")

# =================================================================== charts
# 1. corridor travel time by entry hour
fig, axes = plt.subplots(1, 2, figsize=(12, 4), sharey=True)
for ax, d in zip(axes, ("Northbound", "Southbound")):
    x = full[(full.daytype == "weekday") & (full.dir == d)]
    g = x.groupby("start_hour").agg(n=("obs_min", "size"), med=("obs_min", "median"), p25=("obs_min", lambda s: s.quantile(.25)),
                                    p75=("obs_min", lambda s: s.quantile(.75)), sched=("tp_sched_min", "median"),
                                    tpobs=("tp_obs_min", "median")).reset_index()
    g = g[g.n >= 5]
    ax.fill_between(g.start_hour, g.p25, g.p75, color=vs.BLUE, alpha=0.18, lw=0, label="IQR")
    ax.plot(g.start_hour, g.med, color=vs.BLUE, marker="o", ms=3.5, label="Observed median (all corridor stops)")
    ax.plot(g.start_hour, g.sched, color=vs.ORANGE, ls="--", label="Scheduled (corridor timepoints)")
    ax.plot(g.start_hour, g.tpobs, color=vs.ORANGE, lw=1.2, label="Observed (same timepoints)")
    ax.set_title(f"{d} ({len(x)} weekday near-full trips)")
    ax.set_xlabel("Corridor entry hour"); ax.set_xticks(range(0, 24, 3)); ax.legend(fontsize=7.5)
axes[0].set_ylabel("Minutes")
fig.suptitle(f"US-9 corridor travel time (Lakewood - Old Bridge, {corr_len:.1f} mi) by entry hour", x=0.01, ha="left", fontsize=11, fontweight="semibold")
fig.tight_layout(); fig.savefig(FIG / "corr_travel_time_by_hour.png"); plt.close(fig)

# 2. cumulative profile, route 139, weekday, by period
fig, axes = plt.subplots(1, 2, figsize=(13, 4.5))
for ax, d in zip(axes, ("Inbound", "Outbound")):
    p = prof[(prof.route == 139) & (prof.direction == d) & (prof.daytype == "weekday")]
    if p.empty:
        continue
    base = p[p.period == "all"]
    ax.plot(base.pos_mi, base.cum_sched_min, color=vs.TEXT2, ls="--", lw=1.5, label="Scheduled")
    for i, pk in enumerate(PERIOD_KEYS):
        q = p[p.period == pk]
        if len(q) > 2:
            ax.plot(q.pos_mi, q.cum_obs_min, color=vs.SERIES[i], lw=1.6, label=PERIOD_LABELS[pk])
    for _, r in base.iterrows():
        ax.axvline(r.pos_mi, color=vs.GRID, lw=0.6)
    ax.set_xticks(base.pos_mi, base.stop_desc.str.slice(0, 14), rotation=70, ha="right", fontsize=7)
    ax.set_title(f"Route 139 {d}: cumulative time along US-9 timepoints (weekday)")
    ax.set_ylabel("Minutes from first corridor timepoint"); ax.legend(fontsize=7.5)
fig.tight_layout(); fig.savefig(FIG / "corr_profile_route139.png"); plt.close(fig)

# 3. segment speed map, weekday PM peak
fig, axes = plt.subplots(1, 2, figsize=(12, 7))
for ax, d in zip(axes, ("Northbound", "Southbound")):
    a = seg_agg[(seg_agg.route == 0) & (seg_agg.daytype == "weekday") & (seg_agg.period == "pm") & (seg_agg.dir == d) & (seg_agg.n >= 20)]
    lines = [[(lp.lon[f], lp.lat[f]), (lp.lon[t], lp.lat[t])] for f, t in zip(a.from_loc, a.to_loc)]
    lcol = LineCollection(lines, array=a.med_mph.values, cmap=vs.SEQ_CMAP, norm=plt.Normalize(0, 40), linewidths=np.clip(np.sqrt(a.n) / 4, 1, 6))
    ax.add_collection(lcol)
    cl = loc[loc.in_corr]
    ax.scatter(cl.lon, cl.lat, s=6, color=vs.TEXT2, zorder=3)
    ax.set_xlim(-74.36, -74.18); ax.set_ylim(40.08, 40.46); ax.set_aspect(1 / np.cos(np.radians(40.27)))
    ax.set_title(d); ax.set_xlabel("Longitude"); ax.set_ylabel("Latitude")
fig.suptitle("Median stop-to-stop speed on US-9, weekday PM peak (line width = observations)", x=0.01, ha="left", fontsize=11, fontweight="semibold")
fig.colorbar(lcol, ax=axes, shrink=0.6, label="mph")
fig.savefig(FIG / "corr_segment_speed_map.png"); plt.close(fig)

# 4. slowest segments (minutes per mile)
a = seg_agg[(seg_agg.route == 0) & (seg_agg.daytype == "weekday") & (seg_agg.period == "all") & (seg_agg.n >= 50) & (seg_agg.mi >= 0.2)]
w = a.sort_values("min_per_mi", ascending=False).head(15).iloc[::-1]
lab = (w.dir.str[:2] + " · " + w.from_desc.str.slice(0, 22) + " → " + w.to_desc.str.slice(0, 22)).tolist()
fig, ax = plt.subplots(figsize=(10, 5.5))
vs.hbars(ax, lab, w.min_per_mi.astype(float))
for y, v, n, mi in zip(lab, w.min_per_mi, w.n, w.mi):
    ax.text(v, y, f" {v:.1f} min/mi · {mi:.2f} mi · n={n}", va="center", fontsize=7.5, color=vs.TEXT2)
ax.set_xlim(0, w.min_per_mi.max() * 1.6)
ax.set_title("Slowest US-9 corridor segments, weekday all day (median minutes per mile, n >= 50, >= 0.2 mi)")
ax.set_xlabel("Minutes per mile")
fig.savefig(FIG / "corr_slowest_segments.png"); plt.close(fig)

log("\nfigures ->", FIG)
