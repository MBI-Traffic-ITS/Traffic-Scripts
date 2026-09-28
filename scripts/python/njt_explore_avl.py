"""Explore NJ Transit AVL (vehicle GPS ping) data for the TSP study area.

Reads  data/processed/njt_mar2025/avl.parquet        (from njt_ingest.py)
       data/processed/njt_mar2025/apc_trips.parquet  (from njt_explore_apc.py, optional)
Writes outputs/reports/njt_mar2025/avl_*.csv
       outputs/figures/njt_mar2025/avl_*.png
       data/processed/njt_mar2025/avl_clean.parquet   deduplicated pings with derived fields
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
DEV_SENTINEL = 63  # |deviation| >= 63 is a saturated / unknown value


def log(*a):
    print(*a, flush=True)


MI_PER_KM = 0.621371


def haversine_mi(la1, lo1, la2, lo2):
    la1, lo1, la2, lo2 = map(np.radians, (la1, lo1, la2, lo2))
    a = np.sin((la2 - la1) / 2) ** 2 + np.cos(la1) * np.cos(la2) * np.sin((lo2 - lo1) / 2) ** 2
    return 2 * 3958.8 * np.arcsin(np.sqrt(a))


# --------------------------------------------------------------------------- load
avl = pd.read_parquet(PROC / "avl.parquet")
n_raw = len(avl)
avl = avl.drop_duplicates(["vehicle", "ts", "lat", "lon", "msg_type"]).reset_index(drop=True)
log("=== AVL overview ===")
log(f"rows raw {n_raw:,} -> deduplicated {len(avl):,}")
log("time range:", avl.ts.min(), "->", avl.ts.max())
log("vehicles:", avl.vehicle.nunique())
log("msg types:", avl.msg_type.value_counts().to_dict())
log("onroute share:", round(avl.onroute.mean(), 3))
log("bbox lat", avl.lat.min(), avl.lat.max(), "lon", avl.lon.min(), avl.lon.max())

avl["date"] = avl.ts.dt.normalize()
avl["hour"] = avl.ts.dt.hour
avl["weekend"] = avl.ts.dt.dayofweek >= 5
avl["dev_clean"] = avl.deviation.where(avl.deviation.abs() < DEV_SENTINEL).astype("float64")
log("deviation sentinel share:", round(avl.dev_clean.isna().mean(), 3))

# derived motion from consecutive pings of the same vehicle
avl = avl.sort_values(["vehicle", "ts"]).reset_index(drop=True)
same = avl.vehicle.eq(avl.vehicle.shift())
dt = (avl.ts - avl.ts.shift()).dt.total_seconds().where(same)
dmi = haversine_mi(avl.lat.shift(), avl.lon.shift(), avl.lat, avl.lon).where(same)
avl["gap_sec"] = dt
avl["step_mi"] = dmi
avl["gps_mph"] = (dmi / (dt / 3600)).where((dt > 0) & (dt <= 120))

# infer the units of the reported SPEED field by regressing on GPS-derived speed
m = avl[(avl.speed > 5) & (avl.gps_mph > 3) & (avl.gps_mph < 80) & (avl.gap_sec.between(20, 40))]
ratio = (m.gps_mph / MI_PER_KM / m.speed).median()   # gps km/h over reported value
log(f"median gps(km/h) / reported speed = {ratio:.2f}  "
    f"(~1.0 => device reports km/h, ~1.6 => device reports mph); n={len(m):,}")
speed_unit = "mph" if ratio > 1.3 else "km/h"
avl["speed_mph"] = avl.speed * (1.0 if speed_unit == "mph" else MI_PER_KM)
avl.loc[avl.speed_mph > 80, "speed_mph"] = np.nan
log("reported speed unit assumed:", speed_unit)
log("ping gap sec percentiles:\n", avl.gap_sec.describe(percentiles=[.1, .5, .9, .99]).round(1).to_dict())

avl.to_parquet(PROC / "avl_clean.parquet", index=False)

# ------------------------------------------------------------ summary tables
daily = avl.groupby("date").agg(pings=("msg_id", "size"), vehicles=("vehicle", "nunique"),
                                 onroute=("onroute", "mean"),
                                 mean_dev_min=("dev_clean", "mean")).reset_index()
daily["weekend"] = daily.date.dt.dayofweek >= 5
daily.to_csv(REP / "avl_daily.csv", index=False)
log("\n=== Daily ===\n", daily.to_string(index=False))

by_veh = avl.groupby("vehicle").agg(pings=("msg_id", "size"), days=("date", "nunique"),
                                     first=("ts", "min"), last=("ts", "max"),
                                     onroute=("onroute", "mean")).reset_index()
by_veh.to_csv(REP / "avl_by_vehicle.csv", index=False)

hourly = (avl.groupby(["weekend", "hour"]).agg(pings=("msg_id", "size"), vehicles=("vehicle", "nunique"))
          .reset_index())
n_days = daily.groupby("weekend").size()
hourly["pings_per_day"] = hourly.pings / hourly.weekend.map(n_days)
hourly.to_csv(REP / "avl_hourly.csv", index=False)

moving = avl[(avl.speed_mph > 2) & avl.onroute.eq(1)]
speed_hour = moving.groupby(["weekend", "hour"]).speed_mph.agg(["median", "mean", "size"]).reset_index()
speed_hour.to_csv(REP / "avl_speed_by_hour.csv", index=False)

# --------------------------------------------------------- overlap with APC
overlap = None
trips_path = PROC / "apc_trips.parquet"
if trips_path.exists():
    trips = pd.read_parquet(trips_path)
    apc_buses = set(trips.bus.dropna().astype(int))
    avl_veh = set(avl.vehicle.dropna().astype(int))
    both = apc_buses & avl_veh
    log("\n=== APC / AVL overlap ===")
    log(f"APC buses {len(apc_buses)} | AVL vehicles {len(avl_veh)} | in both {len(both)}")
    t_in = trips[trips.service_date.between(avl.ts.min().normalize(), avl.ts.max().normalize())]
    t_in = t_in[t_in.bus.isin(both)]
    log(f"APC trips in AVL window with a vehicle seen in AVL: {len(t_in):,} of "
        f"{len(trips[trips.service_date.between(avl.ts.min().normalize(), avl.ts.max().normalize())]):,}")
    overlap = (t_in.groupby("route").agg(trips=("trip_uid", "size"), buses=("bus", "nunique"))
               .reset_index().sort_values("trips", ascending=False))
    overlap.to_csv(REP / "avl_apc_overlap_by_route.csv", index=False)
    log(overlap.to_string(index=False))

# ------------------------------------------------------------------ charts
# 1. pings per day
fig, ax = plt.subplots(figsize=(10, 3.4))
vs.bars(ax, daily.date, daily.pings, color=np.where(daily.weekend, vs.ORANGE, vs.BLUE))
ax.set_title("AVL pings per day (orange = weekend)"); ax.set_ylabel("Pings")
ax.xaxis.set_major_formatter(mdates.DateFormatter("%b %d"))
fig.savefig(FIG / "avl_pings_per_day.png"); plt.close(fig)

# 2. active vehicles by hour
fig, ax = plt.subplots(figsize=(8, 3.4))
for wk, c, name in ((False, vs.BLUE, "Weekday"), (True, vs.ORANGE, "Weekend")):
    h = hourly[hourly.weekend == wk].set_index("hour").reindex(range(24))
    ax.plot(h.index, h.vehicles, color=c, label=name)
ax.set_title("Distinct vehicles reporting, by hour of day"); ax.set_xlabel("Hour"); ax.set_ylabel("Vehicles")
ax.set_xticks(range(0, 24, 3)); ax.legend()
fig.savefig(FIG / "avl_vehicles_by_hour.png"); plt.close(fig)

# 3. ping interval
g = avl.gap_sec.dropna()
fig, ax = plt.subplots(figsize=(7, 3.4))
ax.hist(g[g <= 120], bins=np.arange(0, 121, 2), color=vs.BLUE, edgecolor=vs.SURFACE, linewidth=0.4)
ax.set_title(f"Time between consecutive pings of the same vehicle (median {g.median():.0f} s; "
             f"{(g > 120).mean():.1%} of gaps exceed 2 min)")
ax.set_xlabel("Seconds"); ax.set_ylabel("Pings")
fig.savefig(FIG / "avl_ping_interval.png"); plt.close(fig)

# 4. speed distribution, reported vs GPS-derived, moving on-route pings only
fig, ax = plt.subplots(figsize=(8, 3.6))
bins = np.arange(0, 76, 1.5)
ax.hist(moving.speed_mph.dropna(), bins=bins, color=vs.BLUE, alpha=0.85, edgecolor=vs.SURFACE,
        linewidth=0.4, label=f"Reported speed (device reports {speed_unit}; shown in mph)")
ax.hist(moving.gps_mph.dropna().clip(upper=75), bins=bins, histtype="step", color=vs.ORANGE, lw=1.6,
        label="GPS-derived (distance / time between pings)")
ax.set_title("Speed of moving, on-route pings"); ax.set_xlabel("mph"); ax.set_ylabel("Pings"); ax.legend()
fig.savefig(FIG / "avl_speed_hist.png"); plt.close(fig)

# 5. speed by hour
fig, ax = plt.subplots(figsize=(8, 3.4))
for wk, c, name in ((False, vs.BLUE, "Weekday"), (True, vs.ORANGE, "Weekend")):
    h = speed_hour[speed_hour.weekend == wk].set_index("hour").reindex(range(24))
    ax.plot(h.index, h["median"], color=c, label=name)
ax.set_title("Median speed of moving on-route pings by hour"); ax.set_xlabel("Hour"); ax.set_ylabel("mph")
ax.set_xticks(range(0, 24, 3)); ax.legend()
fig.savefig(FIG / "avl_speed_by_hour.png"); plt.close(fig)

# 6. schedule deviation
dv = avl.dev_clean.dropna()
fig, ax = plt.subplots(figsize=(8, 3.4))
ax.hist(dv, bins=np.arange(-30, 61, 1), color=vs.BLUE, edgecolor=vs.SURFACE, linewidth=0.4)
ax.axvline(0, color=vs.TEXT2, lw=1)
ax.set_title(f"Reported schedule deviation per ping (median {dv.median():.0f}, "
             f"{(dv > 5).mean():.0%} more than 5 late; ±{DEV_SENTINEL} sentinels removed)")
ax.set_xlabel("Deviation (minutes, + = late)"); ax.set_ylabel("Pings")
fig.savefig(FIG / "avl_deviation_hist.png"); plt.close(fig)

# 7. spatial density and speed maps
asp = 1 / np.cos(np.radians(avl.lat.mean()))
fig, axes = plt.subplots(1, 2, figsize=(13, 6.5))
hb = axes[0].hexbin(avl.lon, avl.lat, gridsize=90, cmap=vs.SEQ_CMAP, bins="log", mincnt=1, linewidths=0.1)
axes[0].set_title("Ping density (log scale)"); fig.colorbar(hb, ax=axes[0], shrink=0.7, label="pings")
mv = moving.dropna(subset=["speed_mph"])
hb2 = axes[1].hexbin(mv.lon, mv.lat, C=mv.speed_mph, reduce_C_function=np.median, gridsize=90,
                     cmap=vs.SEQ_CMAP, mincnt=20, linewidths=0.1, vmin=0, vmax=55)
axes[1].set_title("Median speed of moving pings (mph)"); fig.colorbar(hb2, ax=axes[1], shrink=0.7, label="mph")
for ax in axes:
    ax.set_aspect(asp); ax.set_xlabel("Longitude"); ax.set_ylabel("Latitude")
fig.savefig(FIG / "avl_maps.png"); plt.close(fig)

# 8. AM vs PM peak weekday speed maps
fig, axes = plt.subplots(1, 2, figsize=(13, 6.5))
for ax, (h0, h1), name in zip(axes, ((6, 9), (15, 18)), ("AM peak 06-09", "PM peak 15-18")):
    x = mv[~mv.weekend & mv.hour.between(h0, h1 - 1)]
    hb = ax.hexbin(x.lon, x.lat, C=x.speed_mph, reduce_C_function=np.median, gridsize=90,
                   cmap=vs.SEQ_CMAP, mincnt=10, linewidths=0.1, vmin=0, vmax=55)
    ax.set_title(f"Weekday {name}: median speed (mph)"); ax.set_aspect(asp)
    ax.set_xlabel("Longitude"); ax.set_ylabel("Latitude")
fig.colorbar(hb, ax=axes, shrink=0.7, label="mph")
fig.savefig(FIG / "avl_speed_maps_peaks.png"); plt.close(fig)

# 9. one sample vehicle-day: latitude and speed over time
vd = (avl[~avl.weekend].groupby(["vehicle", "date"]).size().sort_values(ascending=False))
veh, day = vd.index[len(vd) // 20]  # a busy but not extreme vehicle-day
x = avl[(avl.vehicle == veh) & (avl.date == day)]
fig, axes = plt.subplots(2, 1, figsize=(11, 5.5), sharex=True)
axes[0].plot(x.ts, x.lat, color=vs.BLUE, lw=1.2)
axes[0].set_title(f"Vehicle {veh} on {day.date()}: latitude over time (each run along the corridor is one sweep)")
axes[0].set_ylabel("Latitude")
axes[1].plot(x.ts, x.speed_mph, color=vs.ORANGE, lw=0.9)
axes[1].set_title("Reported speed"); axes[1].set_ylabel("mph")
axes[1].xaxis.set_major_formatter(mdates.DateFormatter("%H:%M"))
fig.savefig(FIG / "avl_sample_vehicle_day.png"); plt.close(fig)

log("\nfigures ->", FIG)
