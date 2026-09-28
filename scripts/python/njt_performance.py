"""On-time performance, schedule adherence, stop performance and load
profiles for the NJ Transit spring-2025 APC data.

Reads  data/processed/njt_mar2025/apc.parquet
Writes outputs/reports/njt_mar2025/perf_*.csv
       outputs/figures/njt_mar2025/perf_*.png
       data/processed/njt_mar2025/perf_{trips,stops,load}.parquet

Definitions (see njt_common.py):
  on-time  = departure at first timepoint / arrival elsewhere within
             [-1, +5] minutes of schedule
  dwell    = departure - arrival, non-terminal stops only
  load     = running boardings - alightings within the trip
"""

import sys
from pathlib import Path

import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import viz_style as vs  # noqa: E402
from njt_common import (EARLY_MIN, LATE_MIN, PERIOD_KEYS, PERIOD_LABELS, PROC, SEATS,  # noqa: E402
                        attach_timepoints, build_trips, load_apc, load_profiles, otp_summary,
                        stop_performance)
from paths import OUTPUTS_FIGURES, OUTPUTS_REPORTS  # noqa: E402

vs.apply()
FIG = OUTPUTS_FIGURES / "njt_mar2025"
REP = OUTPUTS_REPORTS / "njt_mar2025"
FIG.mkdir(parents=True, exist_ok=True)
REP.mkdir(parents=True, exist_ok=True)
C_ONTIME, C_LATE, C_EARLY = vs.BLUE, vs.ORANGE, vs.AQUA


def log(*a):
    print(*a, flush=True)


apc = load_apc()
trips = build_trips(apc)
trips.to_parquet(PROC / "perf_trips.parquet", index=False)
log(f"APC rows {len(apc):,} | trips {len(trips):,} | timepoint records "
    f"{int((apc.is_timepoint & apc.dev_min.notna()).sum()):,}")

# ------------------------------------------------------- on-time performance
otp_route = otp_summary(apc, ["route", "direction", "daytype"])
otp_route_all = otp_summary(apc, ["route", "direction"]).assign(daytype="all")
otp_route = pd.concat([otp_route, otp_route_all]).sort_values(["route", "direction", "daytype"])
otp_route.to_csv(REP / "perf_otp_by_route.csv", index=False)

otp_hour = otp_summary(apc, ["route", "direction", "daytype", "hour"])
otp_hour.to_csv(REP / "perf_otp_by_hour.csv", index=False)

otp_daily = otp_summary(apc, ["service_date", "route", "direction"])
otp_daily.to_csv(REP / "perf_otp_daily.csv", index=False)

# trip end-point OTP (origin departure, destination arrival)
ends = (trips.groupby(["route", "direction", "daytype"], observed=True)
        .agg(trips=("trip_uid", "size"),
             origin_ontime=("origin_otp", lambda s: (s == "ontime").mean()),
             origin_early=("origin_otp", lambda s: (s == "early").mean()),
             origin_late=("origin_otp", lambda s: (s == "late").mean()),
             origin_med_dev=("origin_dev_min", "median"),
             dest_ontime=("dest_otp", lambda s: (s == "ontime").mean()),
             dest_early=("dest_otp", lambda s: (s == "early").mean()),
             dest_late=("dest_otp", lambda s: (s == "late").mean()),
             dest_med_dev=("dest_dev_min", "median"),
             dest_p90_dev=("dest_dev_min", lambda s: s.quantile(.9)))
        .reset_index())
ends.to_csv(REP / "perf_otp_trip_ends.csv", index=False)

log("\n=== On-time performance at timepoints (all days) ===")
log(otp_route[otp_route.daytype == "all"][["route", "direction", "n", "early", "ontime", "late", "med_dev", "p90_dev"]]
    .round(2).to_string(index=False))
log("\n=== Trip end-points, weekday ===")
log(ends[ends.daytype == "weekday"][["route", "direction", "trips", "origin_ontime", "origin_late",
                                     "dest_ontime", "dest_late", "dest_med_dev", "dest_p90_dev"]]
    .round(2).to_string(index=False))

# ------------------------------------------------------- schedule adherence
# Deviation progression along the route at each timepoint.
adh = otp_summary(apc, ["route", "direction", "stop_id"])
tp_meta = (apc[apc.is_timepoint].groupby(["route", "direction", "stop_id"], observed=True)
           .agg(stop_desc=("stop_desc", "first"), stop_seq=("stop_seq", "median"),
                lat=("lat", "median"), lon=("lon", "median")).reset_index())
adh = adh.merge(tp_meta, on=["route", "direction", "stop_id"]).sort_values(["route", "direction", "stop_seq"])
adh.to_csv(REP / "perf_adherence_by_timepoint.csv", index=False)

# Running-time ratio (observed / scheduled) per trip, by route/direction/period.
ok = trips[trips.tt_ok & (trips.sched_tt_min > 0)].copy()
ok["tt_ratio"] = ok.obs_tt_min / ok.sched_tt_min
rt_ratio = (ok.groupby(["route", "direction", "daytype", "trip_period"], observed=True)
            .agg(trips=("trip_uid", "size"), med_obs_tt=("obs_tt_min", "median"),
                 med_sched_tt=("sched_tt_min", "median"), med_ratio=("tt_ratio", "median"),
                 p90_ratio=("tt_ratio", lambda s: s.quantile(.9)),
                 cv_obs_tt=("obs_tt_min", lambda s: s.std() / s.mean()))
            .reset_index())
rt_ratio.to_csv(REP / "perf_running_time_by_period.csv", index=False)

# ------------------------------------------------------- stop performance
stops = attach_timepoints(stop_performance(apc, ["route", "direction", "stop_id"]))
stops.to_csv(REP / "perf_stop_performance.csv", index=False)
stops_period = attach_timepoints(stop_performance(apc, ["route", "direction", "stop_id", "daytype", "period"]),
                                 ["route", "direction", "stop_id", "daytype", "period"])
stops_all = stop_performance(apc, ["stop_id"]).sort_values("boardings", ascending=False)
stops_all.to_csv(REP / "perf_stop_performance_all_routes.csv", index=False)
stops.to_parquet(PROC / "perf_stops.parquet", index=False)
stops_period.to_parquet(PROC / "perf_stops_by_period.parquet", index=False)

log("\n=== Worst timepoints by on-time share (n >= 100) ===")
w = stops[(stops.n_tp >= 100)].sort_values("ontime").head(10)
log(w[["route", "direction", "stop_desc", "n_tp", "ontime", "late", "med_dev"]].round(2).to_string(index=False))
log("\n=== Longest median dwell, non-terminal stops (n >= 100) ===")
log(stops[stops.n >= 100].sort_values("med_dwell_s", ascending=False).head(10)
    [["route", "direction", "stop_desc", "n", "boardings_per_trip", "alightings_per_trip", "med_dwell_s"]]
    .round(2).to_string(index=False))

# ------------------------------------------------------- load profiles
load_all = load_profiles(apc).assign(daytype="all", trip_period="all")
load_dt = load_profiles(apc, ["daytype"]).assign(trip_period="all")
load_dp = load_profiles(apc, ["daytype", "trip_period"])
load = pd.concat([load_all, load_dt, load_dp], ignore_index=True)
load.to_csv(REP / "perf_load_profiles.csv", index=False)
load.to_parquet(PROC / "perf_load.parquet", index=False)

peak = (load[(load.daytype == "weekday") & (load.trip_period != "all")]
        .sort_values("mean_load", ascending=False)
        .groupby(["route", "direction", "trip_period"], observed=True).head(1)
        [["route", "direction", "trip_period", "pattern", "stop_seq", "stop_desc", "mean_load", "p90_load", "trips"]])
peak.to_csv(REP / "perf_max_load_points.csv", index=False)
log("\n=== Weekday max-load point per route/direction/period ===")
log(peak.sort_values(["route", "direction", "trip_period"]).round(1).to_string(index=False))

# =========================================================== charts
routes_by_size = trips.groupby("route").size().sort_values(ascending=False).index.tolist()
top4 = routes_by_size[:4]

# 1. OTP by route and direction, stacked early / on-time / late
o = otp_route[otp_route.daytype == "all"].copy()
o["label"] = o.route.astype(str) + " " + o.direction.str[:3]
o = o.sort_values("ontime")
fig, ax = plt.subplots(figsize=(8, 5))
y = o.label.tolist()
ax.barh(y, o.early, height=0.8, color=C_EARLY, edgecolor=vs.SURFACE, linewidth=1.5, label="Early (< -1 min)")
ax.barh(y, o.ontime, left=o.early, height=0.8, color=C_ONTIME, edgecolor=vs.SURFACE, linewidth=1.5, label="On time")
ax.barh(y, o.late, left=o.early + o.ontime, height=0.8, color=C_LATE, edgecolor=vs.SURFACE, linewidth=1.5, label="Late (> 5 min)")
for yy, v, n in zip(y, o.ontime, o.n):
    ax.text(1.005, yy, f"{v:.0%}  (n={n:,})", va="center", fontsize=8, color=vs.TEXT2)
ax.set_xlim(0, 1.25); ax.xaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: f"{v:.0%}" if v <= 1 else ""))
ax.set_title(f"On-time performance at timepoints by route and direction (window {EARLY_MIN:+.0f}/{LATE_MIN:+.0f} min)")
ax.legend(loc="lower right", ncol=3)
fig.savefig(FIG / "perf_otp_by_route.png"); plt.close(fig)

# 2. OTP by hour, weekday, top routes
fig, axes = plt.subplots(2, 2, figsize=(11, 6.5), sharex=True, sharey=True)
for ax, rt in zip(axes.flat, top4):
    for d, c in zip(("Inbound", "Outbound"), (vs.BLUE, vs.ORANGE)):
        x = otp_hour[(otp_hour.route == rt) & (otp_hour.direction == d) & (otp_hour.daytype == "weekday") & (otp_hour.n >= 20)]
        ax.plot(x.hour, x.ontime, color=c, marker="o", ms=3.5, label=f"{d} on-time")
        ax.plot(x.hour, x.late, color=c, ls="--", lw=1.2, label=f"{d} late")
    ax.set_title(f"Route {rt}: weekday on-time and late share by hour")
    ax.set_xticks(range(0, 24, 3)); ax.set_ylim(0, 1)
    ax.yaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: f"{v:.0%}"))
    ax.legend(fontsize=7.5, ncol=2, loc="upper right")
axes[1, 0].set_xlabel("Hour of day"); axes[1, 1].set_xlabel("Hour of day")
fig.savefig(FIG / "perf_otp_by_hour.png"); plt.close(fig)

# 3. schedule adherence along the route (deviation at successive timepoints)
fig, axes = plt.subplots(2, 2, figsize=(12, 7))
for ax, rt in zip(axes.flat, top4):
    for d, c in zip(("Inbound", "Outbound"), (vs.BLUE, vs.ORANGE)):
        x = adh[(adh.route == rt) & (adh.direction == d) & (adh.n >= 50)].sort_values("stop_seq")
        if x.empty:
            continue
        pos = np.arange(len(x))
        ax.fill_between(pos, x.p10_dev, x.p90_dev, color=c, alpha=0.15, lw=0)
        ax.plot(pos, x.med_dev, color=c, marker="o", ms=3.5, label=f"{d} median (p10-p90 band)")
        if d == "Inbound":
            ax.set_xticks(pos, x.stop_desc.str.slice(0, 10), rotation=60, ha="right", fontsize=7)
    ax.axhspan(EARLY_MIN, LATE_MIN, color=vs.GRID, alpha=0.5, lw=0)
    ax.axhline(0, color=vs.TEXT2, lw=0.8)
    ax.set_title(f"Route {rt}")
    ax.set_ylabel("Minutes late (+)"); ax.legend(fontsize=7.5)
fig.suptitle("Schedule adherence: median deviation at successive timepoints, p10-p90 band, grey = on-time window "
             "(inbound timepoint labels shown)", x=0.01, ha="left", fontsize=11, fontweight="semibold")
fig.tight_layout()
fig.savefig(FIG / "perf_adherence_along_route.png"); plt.close(fig)

# 4. daily on-time trend per route
fig, ax = plt.subplots(figsize=(11, 3.8))
for i, rt in enumerate(top4):
    x = otp_daily[otp_daily.route == rt].groupby("service_date").apply(
        lambda g: np.average(g.ontime, weights=g.n), include_groups=False)
    ax.plot(x.index, x.values, color=vs.SERIES[i], lw=1.6, label=f"Route {rt}")
ax.yaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: f"{v:.0%}"))
ax.xaxis.set_major_formatter(mdates.DateFormatter("%b %d"))
ax.set_title("Daily on-time share at timepoints (dips on weekends are small-sample days)")
ax.set_ylabel("On-time share"); ax.legend(ncol=4)
fig.savefig(FIG / "perf_otp_daily.png"); plt.close(fig)

# 5. worst timepoints
w = stops[stops.n_tp >= 100].sort_values("ontime").head(15).iloc[::-1]
lab = (w.route.astype(str) + " " + w.direction.str[:3] + " · " + w.stop_desc.str.slice(0, 28)).tolist()
fig, ax = plt.subplots(figsize=(9, 5.5))
ax.barh(lab, w.early, height=0.8, color=C_EARLY, edgecolor=vs.SURFACE, linewidth=1.5, label="Early")
ax.barh(lab, w.ontime, left=w.early, height=0.8, color=C_ONTIME, edgecolor=vs.SURFACE, linewidth=1.5, label="On time")
ax.barh(lab, w.late, left=w.early + w.ontime, height=0.8, color=C_LATE, edgecolor=vs.SURFACE, linewidth=1.5, label="Late")
ax.xaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: f"{v:.0%}"))
ax.set_title("Timepoints with the lowest on-time share (n >= 100 observations)"); ax.legend(loc="lower right", ncol=3)
fig.savefig(FIG / "perf_worst_timepoints.png"); plt.close(fig)

# 6. stop performance: dwell vs activity per stop, top routes
s = stops[(stops.n >= 100) & stops.med_dwell_s.notna() & stops.route.isin(top4)]
fig, ax = plt.subplots(figsize=(7.5, 5))
for i, rt in enumerate(top4):
    x = s[s.route == rt]
    ax.scatter(x.boardings_per_trip + x.alightings_per_trip, x.med_dwell_s, s=np.sqrt(x.n) * 1.3,
               color=vs.SERIES[i], alpha=0.6, lw=0, label=f"Route {rt}")
for _, r in s.sort_values("med_dwell_s", ascending=False).head(6).iterrows():
    ax.annotate(r.stop_desc[:22], (r.boardings_per_trip + r.alightings_per_trip, r.med_dwell_s),
                fontsize=7, color=vs.TEXT2, xytext=(4, 2), textcoords="offset points")
ax.set_xlabel("Average boardings + alightings per trip"); ax.set_ylabel("Median dwell (s)")
ax.set_title("Stop performance: dwell vs activity (one dot per route-direction-stop, size = trips)")
ax.legend()
fig.savefig(FIG / "perf_stop_dwell_vs_activity.png"); plt.close(fig)

# 7. load profiles per route: one figure per route, panels per direction, lines per period
wk = load[(load.daytype == "weekday")]
for rt in routes_by_size:
    dirs = [d for d in ("Inbound", "Outbound") if not wk[(wk.route == rt) & (wk.direction == d)].empty]
    if not dirs:
        continue
    fig, axes = plt.subplots(1, len(dirs), figsize=(6.5 * len(dirs), 4.2), squeeze=False)
    for ax, d in zip(axes[0], dirs):
        sub = wk[(wk.route == rt) & (wk.direction == d)]
        pat = sub[sub.trip_period == "all"].groupby("pattern").trips.max().idxmax()
        sub = sub[sub.pattern == pat]
        base = sub[sub.trip_period == "all"].sort_values("stop_seq")
        ax.fill_between(base.stop_seq, 0, base.p90_load, color=vs.BLUE, alpha=0.12, lw=0, label="p90 load, all day")
        for i, pk in enumerate(PERIOD_KEYS):
            x = sub[sub.trip_period == pk].sort_values("stop_seq")
            if x.empty or x.trips.iloc[0] < 20:
                continue
            ax.plot(x.stop_seq, x.mean_load, color=vs.SERIES[i], lw=1.6, label=f"{PERIOD_LABELS[pk]} ({int(x.trips.iloc[0])} trips)")
        ax.axhline(SEATS, color=vs.TEXT2, lw=0.8, ls="--")
        ax.text(base.stop_seq.max(), SEATS, f"seated capacity {SEATS} ", fontsize=7.5, color=vs.TEXT2, va="bottom", ha="right")
        ax.set_title(f"Route {rt} {d}, pattern {pat}: weekday mean load by period")
        ax.set_xlabel("Stop sequence"); ax.set_ylabel("Passengers on board")
        ax.set_ylim(0, max(SEATS * 1.15, base.p90_load.max() * 1.1)); ax.legend(fontsize=7.5, loc="upper left")
    fig.savefig(FIG / f"perf_load_profile_route{rt}.png"); plt.close(fig)

# 8. max load by period per route (weekday)
mx = (wk[wk.trip_period != "all"].groupby(["route", "direction", "trip_period"], observed=True).mean_load.max()
      .reset_index())
fig, axes = plt.subplots(1, 2, figsize=(11, 4), sharey=True)
for ax, d in zip(axes, ("Inbound", "Outbound")):
    x = mx[mx.direction == d].pivot(index="route", columns="trip_period", values="mean_load").reindex(routes_by_size)
    x = x.reindex(columns=PERIOD_KEYS)
    pos = np.arange(len(x)); w_ = 0.16
    for i, pk in enumerate(PERIOD_KEYS):
        ax.bar(pos + (i - 2) * w_, x[pk].fillna(0), width=w_, color=vs.SERIES[i], edgecolor=vs.SURFACE, linewidth=0.8,
               label=PERIOD_LABELS[pk])
    ax.set_xticks(pos, [str(r) for r in x.index]); ax.set_xlabel("Route")
    ax.set_title(f"{d}: weekday peak-point mean load by period")
axes[0].set_ylabel("Passengers on board at max-load point"); axes[0].legend(fontsize=7.5)
fig.savefig(FIG / "perf_max_load_by_period.png"); plt.close(fig)

log("\nfigures ->", FIG)
log("reports ->", REP)
