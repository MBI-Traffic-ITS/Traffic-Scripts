"""Explore NJ Transit APC (boarding / alighting) data, March-April 2025.

Reads  data/processed/njt_mar2025/apc.parquet   (from njt_ingest.py)
Writes outputs/reports/njt_mar2025/apc_*.csv     summary tables
       outputs/figures/njt_mar2025/apc_*.png     charts
       data/processed/njt_mar2025/apc_trips.parquet     one row per trip
       data/processed/njt_mar2025/apc_segments.parquet  one row per stop-to-stop segment
"""

import sys
from pathlib import Path

import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import viz_style as vs  # noqa: E402
from paths import DATA_PROCESSED, OUTPUTS_FIGURES, OUTPUTS_REPORTS  # noqa: E402

vs.apply()
PROC = DATA_PROCESSED / "njt_mar2025"
FIG = OUTPUTS_FIGURES / "njt_mar2025"
REP = OUTPUTS_REPORTS / "njt_mar2025"
FIG.mkdir(parents=True, exist_ok=True)
REP.mkdir(parents=True, exist_ok=True)


def log(*a):
    print(*a, flush=True)


# --------------------------------------------------------------------------- load
apc = pd.read_parquet(PROC / "apc.parquet")
apc["trip_uid"] = apc["service_date"].dt.strftime("%Y%m%d") + "_" + apc["trip_key"].astype(str)
apc = apc.sort_values(["trip_uid", "stop_seq"]).reset_index(drop=True)
apc["dow"] = apc["service_date"].dt.dayofweek
apc["weekend"] = apc["dow"] >= 5

log("=== APC overview ===")
log("rows:", f"{len(apc):,}")
log("service dates:", apc.service_date.min().date(), "->", apc.service_date.max().date(),
    f"({apc.service_date.nunique()} days)")
log("routes:", apc.route.nunique(), "| trips:", apc.trip_uid.nunique(), "| buses:", apc.bus.nunique(),
    "| stops:", apc.stop_id.nunique(), "| patterns:", apc.pattern.nunique())
log("direction:", apc.direction.value_counts().to_dict())
log("null share: arr", apc.arr_time_sec.isna().mean().round(3), "dep", apc.dep_time_sec.isna().mean().round(3),
    "sched", apc.sched_time_sec.isna().mean().round(3))
log("boardings total:", int(apc.boardings.sum()), "alightings total:", int(apc.alightings.sum()))


# --------------------------------------------------------------- fix midnight wrap
def unwrap(group_col, time_col):
    """Within each trip, add 24h whenever the clock time steps back by > 12h."""
    t = apc[time_col].astype("float64")
    prev = t.groupby(apc[group_col]).ffill().groupby(apc[group_col]).shift()
    back = (t - prev) < -12 * 3600
    bump = back.groupby(apc[group_col]).cumsum() * 86400
    return t + bump


for c in ("arr_time_sec", "dep_time_sec", "sched_time_sec"):
    apc[c] = unwrap("trip_uid", c)

apc["dwell_sec"] = apc["dep_time_sec"] - apc["arr_time_sec"]
apc["sched_dev_sec"] = apc["arr_time_sec"] - apc["sched_time_sec"]  # + = late
apc["activity"] = apc["boardings"].fillna(0) + apc["alightings"].fillna(0)
apc["load"] = (apc["boardings"].fillna(0) - apc["alightings"].fillna(0)).groupby(apc["trip_uid"]).cumsum()
apc["hour"] = (apc["arr_time_sec"] // 3600) % 24

# --------------------------------------------------------------------- trips
first_dep = apc.dropna(subset=["dep_time_sec"]).groupby("trip_uid")["dep_time_sec"].first()
trips = (apc.groupby("trip_uid")
         .agg(service_date=("service_date", "first"), route=("route", "first"),
              route_name=("route_name", "first"), direction=("direction", "first"),
              pattern=("pattern", "first"), bus=("bus", "first"), block=("block", "first"),
              trip_start_sec=("trip_start_sec", "first"), trip_end_sec=("trip_end_sec", "first"),
              n_stops=("stop_seq", "size"), n_obs_stops=("arr_time_sec", "count"),
              boardings=("boardings", "sum"), alightings=("alightings", "sum"),
              max_load=("load", "max"), min_load=("load", "min"),
              first_arr=("arr_time_sec", "min"), last_arr=("arr_time_sec", "max"),
              first_sched=("sched_time_sec", "min"), last_sched=("sched_time_sec", "max"),
              weekend=("weekend", "first"))
         .reset_index())
trips["first_dep"] = trips["trip_uid"].map(first_dep)
trips["obs_tt_min"] = (trips["last_arr"] - trips["first_dep"]) / 60
trips["sched_tt_min"] = (trips["last_sched"] - trips["first_sched"]) / 60
trips["planned_tt_min"] = ((trips["trip_end_sec"] - trips["trip_start_sec"]) % 86400) / 60
trips["start_hour"] = (trips["trip_start_sec"] // 3600).astype("Int64")
trips["obs_coverage"] = trips["n_obs_stops"] / trips["n_stops"]
trips["ba_imbalance"] = trips["boardings"] - trips["alightings"]
# Usable travel time: most stops observed and value in a sane range.
trips["tt_ok"] = (trips["obs_coverage"] >= 0.5) & trips["obs_tt_min"].between(3, 240)
trips.to_parquet(PROC / "apc_trips.parquet", index=False)

log("\n=== Trips ===")
log("trips/day:", trips.groupby("service_date").size().describe()[["mean", "min", "max"]].round(0).to_dict())
log("observed-stop coverage: median", round(trips.obs_coverage.median(), 2),
    "| trips with usable travel time:", round(trips.tt_ok.mean(), 3))
log("boarding-alighting imbalance per trip: mean", round(trips.ba_imbalance.mean(), 2),
    "| |imb|>5 share", round((trips.ba_imbalance.abs() > 5).mean(), 3))
log("negative min load share:", round((trips.min_load < 0).mean(), 3))

# ------------------------------------------------------------------ segments
seg = apc[["trip_uid", "route", "direction", "pattern", "stop_seq", "stop_id", "stop_desc",
           "dep_time_sec", "arr_time_sec", "lat", "lon", "hour", "weekend"]].copy()
nxt = seg.groupby("trip_uid").shift(-1)
seg["to_stop_id"] = nxt["stop_id"]
seg["to_stop_desc"] = nxt["stop_desc"]
seg["to_lat"], seg["to_lon"] = nxt["lat"], nxt["lon"]
seg["seg_tt_sec"] = nxt["arr_time_sec"] - seg["dep_time_sec"]
la1, lo1, la2, lo2 = (np.radians(seg[c].astype("float64")) for c in ("lat", "lon", "to_lat", "to_lon"))
a = np.sin((la2 - la1) / 2) ** 2 + np.cos(la1) * np.cos(la2) * np.sin((lo2 - lo1) / 2) ** 2
seg["seg_km"] = 2 * 6371 * np.arcsin(np.sqrt(a))
seg = seg.dropna(subset=["seg_tt_sec", "to_stop_id"])
seg = seg[(seg.seg_tt_sec > 0) & (seg.seg_tt_sec < 3600)].copy()
seg["seg_kmh"] = seg["seg_km"] / (seg["seg_tt_sec"] / 3600)
seg.to_parquet(PROC / "apc_segments.parquet", index=False)
log("\n=== Segments ===")
log("segments:", f"{len(seg):,}", "| median seg time s:", seg.seg_tt_sec.median(),
    "| median seg km:", round(seg.seg_km.median(), 3),
    "| median implied speed km/h:", round(seg.seg_kmh.replace([np.inf], np.nan).median(), 1))

# ------------------------------------------------------------ summary tables
ok_tt = trips[trips.tt_ok]
by_route = (trips.groupby(["route", "route_name"])
            .agg(trips=("trip_uid", "size"), boardings=("boardings", "sum"),
                 alightings=("alightings", "sum"), med_sched_tt_min=("sched_tt_min", "median"),
                 med_max_load=("max_load", "median"))
            .reset_index())
by_route = by_route.merge(ok_tt.groupby("route").obs_tt_min.median().rename("med_obs_tt_min"),
                          on="route", how="left").sort_values("boardings", ascending=False)
by_route.to_csv(REP / "apc_by_route.csv", index=False)
log("\n=== By route (top 10) ===\n", by_route.head(10).to_string(index=False))

by_stop = (apc.groupby(["stop_id", "stop_desc"])
           .agg(records=("trip_uid", "size"), boardings=("boardings", "sum"),
                alightings=("alightings", "sum"), med_dwell_s=("dwell_sec", "median"),
                lat=("lat", "median"), lon=("lon", "median"))
           .reset_index().sort_values("boardings", ascending=False))
by_stop.to_csv(REP / "apc_by_stop.csv", index=False)

daily = (apc.groupby("service_date").agg(boardings=("boardings", "sum"), alightings=("alightings", "sum"),
                                          trips=("trip_uid", "nunique"), buses=("bus", "nunique"))
         .reset_index())
daily["weekend"] = daily.service_date.dt.dayofweek >= 5
daily.to_csv(REP / "apc_daily.csv", index=False)

hourly = (apc.dropna(subset=["hour"]).groupby(["weekend", "hour"])
          .agg(boardings=("boardings", "sum"), alightings=("alightings", "sum"))
          .reset_index())
n_days = daily.groupby("weekend").size()
hourly["boardings_per_day"] = hourly.boardings / hourly.weekend.map(n_days)
hourly["alightings_per_day"] = hourly.alightings / hourly.weekend.map(n_days)
hourly.to_csv(REP / "apc_hourly.csv", index=False)

tt_hour = (ok_tt.groupby(["route", "direction", "start_hour"])
           .agg(n=("trip_uid", "size"), obs_p25=("obs_tt_min", lambda s: s.quantile(.25)),
                obs_med=("obs_tt_min", "median"), obs_p75=("obs_tt_min", lambda s: s.quantile(.75)),
                sched_med=("sched_tt_min", "median"))
           .reset_index())
tt_hour.to_csv(REP / "apc_travel_time_by_hour.csv", index=False)

# ------------------------------------------------------------------ charts
top_routes = by_route.route.head(4).tolist()

# 1. daily ridership
fig, ax = plt.subplots(figsize=(10, 3.6))
col = np.where(daily.weekend, vs.ORANGE, vs.BLUE)
vs.bars(ax, daily.service_date, daily.boardings, color=col)
ax.set_title("Daily boardings, all routes (orange = weekend)")
ax.set_ylabel("Boardings")
ax.xaxis.set_major_formatter(mdates.DateFormatter("%b %d"))
fig.savefig(FIG / "apc_daily_boardings.png"); plt.close(fig)

# 2. hourly profile weekday vs weekend
fig, axes = plt.subplots(1, 2, figsize=(11, 3.6), sharey=True)
for ax, wk, name in zip(axes, (False, True), ("Weekday", "Weekend")):
    h = hourly[hourly.weekend == wk].set_index("hour").reindex(range(24)).fillna(0)
    ax.plot(h.index, h.boardings_per_day, color=vs.BLUE, label="Boardings")
    ax.plot(h.index, h.alightings_per_day, color=vs.ORANGE, label="Alightings")
    ax.set_title(f"{name}: average passengers per hour")
    ax.set_xlabel("Hour of day"); ax.set_xticks(range(0, 24, 3))
axes[0].set_ylabel("Passengers per day"); axes[0].legend()
fig.savefig(FIG / "apc_hourly_profile.png"); plt.close(fig)

# 3. boardings by route
r = by_route.head(15).iloc[::-1]
fig, ax = plt.subplots(figsize=(8, 5))
labels = r.route.astype(str).tolist()
vs.hbars(ax, labels, r.boardings.astype(float))
for y, v in zip(labels, r.boardings):
    ax.text(v, y, f" {v:,.0f}", va="center", fontsize=8, color=vs.TEXT2)
ax.set_title("Total boardings by route (top 15)"); ax.set_xlabel("Boardings"); ax.set_ylabel("Route")
fig.savefig(FIG / "apc_boardings_by_route.png"); plt.close(fig)

# 4. top stops
s = by_stop.head(20).iloc[::-1]
fig, ax = plt.subplots(figsize=(9, 6))
lab = s.stop_desc.str.slice(0, 38).tolist()
vs.hbars(ax, lab, s.boardings.astype(float), color=vs.BLUE, label="Boardings")
ax.barh(lab, -s.alightings.astype(float), height=0.8, color=vs.ORANGE, edgecolor=vs.SURFACE,
        linewidth=1.5, label="Alightings")
ax.axvline(0, color=vs.TEXT2, lw=0.8)
ax.set_title("Top 20 stops by boardings (alightings shown to the left)")
ax.set_xlabel("Passengers"); ax.legend(loc="lower right")
ax.xaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: f"{abs(v):,.0f}"))
fig.savefig(FIG / "apc_top_stops.png"); plt.close(fig)

# 5. travel time by start hour, top routes, small multiples
fig, axes = plt.subplots(2, 2, figsize=(11, 6.5), sharex=True)
dirs = sorted(trips.direction.dropna().unique())
for ax, rt in zip(axes.flat, top_routes):
    for d, c in zip(dirs, (vs.BLUE, vs.ORANGE)):
        x = tt_hour[(tt_hour.route == rt) & (tt_hour.direction == d) & (tt_hour.n >= 3)]
        if x.empty:
            continue
        ax.fill_between(x.start_hour, x.obs_p25, x.obs_p75, color=c, alpha=0.18, lw=0)
        ax.plot(x.start_hour, x.obs_med, color=c, label=f"{d} observed (median, IQR)")
        ax.plot(x.start_hour, x.sched_med, color=c, ls="--", lw=1.2, label=f"{d} scheduled")
    ax.set_title(f"Route {rt}: end-to-end travel time by trip start hour")
    ax.set_xticks(range(0, 24, 3)); ax.legend(fontsize=7.5)
axes[0, 0].set_ylabel("Minutes"); axes[1, 0].set_ylabel("Minutes")
axes[1, 0].set_xlabel("Trip start hour"); axes[1, 1].set_xlabel("Trip start hour")
fig.savefig(FIG / "apc_travel_time_by_hour.png"); plt.close(fig)

# 6. observed vs scheduled travel time
ok = ok_tt[ok_tt.sched_tt_min.notna() & (ok_tt.sched_tt_min > 0)]
fig, ax = plt.subplots(figsize=(5.5, 5.5))
ax.hexbin(ok.sched_tt_min, ok.obs_tt_min, gridsize=45, cmap=vs.SEQ_CMAP, mincnt=1, linewidths=0.2)
lim = float(np.nanpercentile(ok.obs_tt_min, 99.5))
ax.plot([0, lim], [0, lim], color=vs.TEXT2, lw=1, ls="--")
ax.set_xlim(0, lim); ax.set_ylim(0, lim)
ax.set_title("Observed vs scheduled trip travel time (all trips)")
ax.set_xlabel("Scheduled minutes (first to last timepoint)"); ax.set_ylabel("Observed minutes")
fig.savefig(FIG / "apc_obs_vs_sched_tt.png"); plt.close(fig)

# 7. load profile for the busiest pattern of the top route
rt = top_routes[0]
pat = trips[trips.route == rt].groupby(["direction", "pattern"]).size().idxmax()
sub = apc[(apc.route == rt) & (apc.direction == pat[0]) & (apc.pattern == pat[1])]
prof = sub.groupby(["stop_seq", "stop_desc"]).agg(load=("load", "mean"), on=("boardings", "mean"),
                                                   off=("alightings", "mean")).reset_index()
fig, ax = plt.subplots(figsize=(11, 4.2))
vs.bars(ax, prof.stop_seq.astype(float), prof.on.astype(float), color=vs.BLUE, label="Avg boardings")
ax.bar(prof.stop_seq.astype(float), -prof.off.astype(float), width=0.8, color=vs.ORANGE,
       edgecolor=vs.SURFACE, linewidth=1.5, label="Avg alightings")
ax.plot(prof.stop_seq.astype(float), prof.load.astype(float), color=vs.TEXT, lw=1.8, label="Avg load after stop")
ax.axhline(0, color=vs.TEXT2, lw=0.8)
ax.set_title(f"Route {rt} {pat[0]} pattern {pat[1]}: average load profile along the route")
ax.set_xlabel("Stop sequence"); ax.set_ylabel("Passengers"); ax.legend()
fig.savefig(FIG / f"apc_load_profile_route{rt}.png"); plt.close(fig)

# 8. dwell time vs stop activity
d = apc[(apc.dwell_sec >= 0) & (apc.dwell_sec < 600)].copy()
d["act_bin"] = pd.cut(d.activity.astype(float), [-1, 0, 1, 2, 4, 7, 10, 15, 25, 1000],
                      labels=["0", "1", "2", "3-4", "5-7", "8-10", "11-15", "16-25", "26+"])
q = d.groupby("act_bin", observed=True).dwell_sec.quantile([.25, .5, .75]).unstack()
fig, ax = plt.subplots(figsize=(7, 3.8))
x = np.arange(len(q))
ax.fill_between(x, q[.25], q[.75], color=vs.BLUE, alpha=0.18, lw=0)
ax.plot(x, q[.5], color=vs.BLUE, marker="o", ms=5)
ax.set_xticks(x, q.index.astype(str)); ax.set_xlabel("Boardings + alightings at stop"); ax.set_ylabel("Dwell time (s)")
ax.set_title("Dwell time vs passenger activity (median, IQR band)")
fig.savefig(FIG / "apc_dwell_vs_activity.png"); plt.close(fig)

# 9. schedule deviation at timepoints
sd = apc.sched_dev_sec.dropna() / 60
sd = sd[sd.between(-30, 60)]
fig, ax = plt.subplots(figsize=(8, 3.6))
ax.hist(sd, bins=np.arange(-30, 61, 1), color=vs.BLUE, edgecolor=vs.SURFACE, linewidth=0.5)
ax.axvline(0, color=vs.TEXT2, lw=1)
for v in (-1, 5):
    ax.axvline(v, color=vs.ORANGE, lw=1, ls="--")
ax.set_title(f"Arrival deviation from schedule at timepoints (median {sd.median():.1f} min, "
             f"{(sd > 5).mean():.0%} more than 5 min late, {(sd < -1).mean():.0%} early)")
ax.set_xlabel("Minutes late (+) / early (-)"); ax.set_ylabel("Stop records")
fig.savefig(FIG / "apc_schedule_deviation.png"); plt.close(fig)

# 10. segment speed by hour, top routes
sg = seg[seg.route.isin(top_routes) & seg.seg_kmh.between(1, 120)]
sp = sg.groupby(["route", "hour"]).seg_kmh.median().unstack(0)
fig, ax = plt.subplots(figsize=(9, 3.8))
for i, rt in enumerate(top_routes):
    if rt in sp:
        ax.plot(sp.index, sp[rt], color=vs.SERIES[i], label=f"Route {rt}")
ax.set_title("Median stop-to-stop speed by hour (straight-line distance / segment time)")
ax.set_xlabel("Hour of day"); ax.set_ylabel("km/h"); ax.set_xticks(range(0, 24, 3)); ax.legend()
fig.savefig(FIG / "apc_segment_speed_by_hour.png"); plt.close(fig)

# 11. stop map, boardings sized
fig, ax = plt.subplots(figsize=(7, 7))
bs = by_stop[by_stop.boardings > 0]
ax.scatter(bs.lon, bs.lat, s=np.sqrt(bs.boardings.astype(float)) * 1.2, c=vs.BLUE, alpha=0.45, lw=0)
ax.set_aspect(1 / np.cos(np.radians(bs.lat.mean())))
ax.set_title("Stops, sized by total boardings"); ax.set_xlabel("Longitude"); ax.set_ylabel("Latitude")
fig.savefig(FIG / "apc_stop_map.png"); plt.close(fig)

log("\nfigures ->", FIG)
log("reports ->", REP)
