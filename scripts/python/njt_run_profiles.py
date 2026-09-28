"""Per-run speed profiles along US-9: join each corridor trip (APC) to the AVL
pings of its bus during the trip, so every run becomes a speed-vs-mile trace.

Reads  data/processed/njt_mar2025/corr_trips.parquet   (njt_corridor.py)
       data/processed/njt_mar2025/corr_pings.parquet   (njt_corridor_pings.py)
Writes data/processed/njt_mar2025/corr_runs.parquet       one row per matched run
       data/processed/njt_mar2025/corr_run_pings.parquet  one row per ping in a run
       outputs/reports/njt_mar2025/corr_runs.csv
       outputs/figures/njt_mar2025/corr_run_profiles_139.png

A run is matched when the ping vehicle id equals the APC bus id and the ping
time falls between the trip's first corridor departure and last corridor
arrival (plus MARGIN_S). Runs with fewer than MIN_PINGS pings are dropped.
"""

import sys
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import viz_style as vs  # noqa: E402
from njt_common import PROC  # noqa: E402
from paths import OUTPUTS_FIGURES, OUTPUTS_REPORTS  # noqa: E402

vs.apply()
FIG = OUTPUTS_FIGURES / "njt_mar2025"
REP = OUTPUTS_REPORTS / "njt_mar2025"
MARGIN_S = 90
MIN_PINGS = 10


def log(*a):
    print(*a, flush=True)


trips = pd.read_parquet(PROC / "corr_trips.parquet")
pings = pd.read_parquet(PROC / "corr_pings.parquet", columns=["ts", "vehicle", "pos_mi", "speed_mph", "dir", "moving", "slat", "slon"])
pings = pings.dropna(subset=["vehicle"]).sort_values(["vehicle", "ts"]).reset_index(drop=True)
pings["vehicle"] = pings.vehicle.astype(int)
log(f"trips {len(trips):,} | corridor pings {len(pings):,}")

trips = trips.dropna(subset=["bus", "dep_first", "arr_last"]).copy()
trips["bus"] = trips.bus.astype(int)
trips["t0"] = trips.service_date + pd.to_timedelta(trips.dep_first - MARGIN_S, unit="s")
trips["t1"] = trips.service_date + pd.to_timedelta(trips.arr_last + MARGIN_S, unit="s")

# index pings by vehicle for fast window lookups
veh_groups = {v: (g.ts.values, g.index.values) for v, g in pings.groupby("vehicle")}
run_rows, ping_parts = [], []
for tr in trips.itertuples(index=False):
    g = veh_groups.get(tr.bus)
    if g is None:
        continue
    ts, idx = g
    i0, i1 = np.searchsorted(ts, np.datetime64(tr.t0)), np.searchsorted(ts, np.datetime64(tr.t1), "right")
    if i1 - i0 < MIN_PINGS:
        continue
    sel = pings.iloc[idx[i0:i1]]
    # keep pings travelling in the trip's direction (drops a few pings from the previous/next run at the ends)
    sel = sel[sel.dir == tr.dir]
    if len(sel) < MIN_PINGS:
        continue
    elapsed = (sel.ts - pd.Timestamp(tr.t0) - pd.Timedelta(seconds=MARGIN_S)).dt.total_seconds()
    ping_parts.append(pd.DataFrame({"trip_uid": tr.trip_uid, "ts": sel.ts.values, "elapsed_s": elapsed.values.round(0),
                                    "pos_mi": sel.pos_mi.values, "speed_mph": sel.speed_mph.values, "moving": sel.moving.values,
                                    "slat": sel.slat.values, "slon": sel.slon.values}))
    mv = sel[sel.moving]
    run_rows.append([tr.trip_uid, tr.service_date, tr.route, tr.direction, tr.dir, tr.bus, tr.daytype, tr.period, int(tr.start_hour),
                     tr.mi, tr.obs_min, len(sel), sel.pos_mi.min(), sel.pos_mi.max(),
                     mv.speed_mph.median() if len(mv) else np.nan, sel.speed_mph.mean(), 1 - sel.moving.mean()])
runs = pd.DataFrame(run_rows, columns=["trip_uid", "service_date", "route", "direction", "dir", "bus", "daytype", "period", "start_hour",
                                       "mi", "obs_min", "n_pings", "pos_min", "pos_max", "med_moving_mph", "mean_mph", "stopped_share"])
rp = pd.concat(ping_parts, ignore_index=True)
runs.to_parquet(PROC / "corr_runs.parquet", index=False)
rp.to_parquet(PROC / "corr_run_pings.parquet", index=False)
runs.to_csv(REP / "corr_runs.csv", index=False)
log(f"matched runs {len(runs):,} of {len(trips):,} trips ({len(runs) / len(trips):.0%}) | run pings {len(rp):,} "
    f"| median pings per run {runs.n_pings.median():.0f}")
log(runs.groupby(["route", "dir"]).size().unstack(fill_value=0).to_string())

# ---- chart: route 139 NB weekday AM peak runs, like a Vissim speed-profile figure
locs = pd.read_parquet(PROC / "corr_locs.parquet")
tp = locs[locs.in_corr & locs.is_tp].sort_values("pos_mi")
fig, axes = plt.subplots(2, 1, figsize=(13, 8), sharex=True)
for ax, d in zip(axes, ("Northbound", "Southbound")):
    rr = runs[(runs.route == 139) & (runs.dir == d) & (runs.daytype == "weekday") & (runs.period == "am") & (runs.mi >= 20)].head(12)
    for i, r in enumerate(rr.itertuples(index=False)):
        p = rp[rp.trip_uid == r.trip_uid].sort_values("elapsed_s")
        # break the line where the bus left the road buffer (detour) or pings stopped
        gap = (p.pos_mi.diff().abs() > 0.6) | (p.elapsed_s.diff() > 180)
        y = p.speed_mph.where(~gap)
        ax.plot(p.pos_mi, y, lw=0.9, color=vs.SERIES[i % 8], alpha=0.85, label=f"{r.service_date.date()} {r.start_hour:02d}h bus {r.bus}")
    for _, s in tp.iterrows():
        ax.axvline(s.pos_mi, color=vs.GRID, lw=0.7)
    ax.set_xticks(tp.pos_mi, tp.stop_desc.str.slice(0, 14), rotation=70, ha="right", fontsize=7)
    ax.set_ylabel("Speed (mph)"); ax.set_ylim(0, 70)
    ax.set_title(f"Route 139 {d} · weekday AM peak · {len(rr)} runs" + (" · travel →" if d == "Northbound" else " · travel ←"))
    ax.legend(fontsize=6.5, ncol=3, loc="upper right")
axes[1].set_xlabel("Miles along US-9 from Lakewood Bus Terminal")
fig.tight_layout(); fig.savefig(FIG / "corr_run_profiles_139.png"); plt.close(fig)
log("figure ->", FIG / "corr_run_profiles_139.png")
