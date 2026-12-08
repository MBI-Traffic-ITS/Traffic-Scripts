"""Shared loading, preparation and metric functions for the NJ Transit
APC / AVL tables.

Every NJT script imports from here so definitions (on-time window, periods,
midnight unwrapping, load calculation) and the dataset folders live in one
place.

Dataset selection
-----------------
Set the environment variable ``NJT_DATASET`` to one of the keys in
``DATASETS`` (default: the newest, ``sep2026``). Every script then reads the
raw files of that dataset and writes to its own processed / figures / reports
folders, so the two periods never overwrite each other:

    NJT_DATASET=mar2025 python scripts/python/njt_ingest.py
    python scripts/python/njt_pipeline.py --dataset sep2026   # all steps
"""

import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from paths import DATA_PROCESSED, DATA_RAW, OUTPUTS_FIGURES, OUTPUTS_REPORTS  # noqa: E402

DATASETS = {
    "mar2025": {
        "label": "Spring 2025 (31 Mar - 31 May 2025)",
        "raw": DATA_RAW / "NJ Transit Bus Data" / "Mar 2025",
        "apc": "Boading and Alitghting Data.xlsx",
        "avl": "AVL_TSP_Study.csv",
        "folder": "njt_mar2025",
    },
    "sep2026": {
        "label": "September 2026",
        "raw": DATA_RAW / "NJ Transit Bus Data" / "Sep 2026",
        "apc": "sept_rc_extraction_20261021172150/rc_extraction_20261021172150.csv",
        "avl": "rdtp_rt9/rdtp_rt9.csv",
        "folder": "njt_sep2026",
    },
}
DATASET = os.environ.get("NJT_DATASET", "sep2026").lower()
if DATASET not in DATASETS:
    raise SystemExit(f"NJT_DATASET={DATASET!r} is not one of {sorted(DATASETS)}")
DS = DATASETS[DATASET]
LABEL = DS["label"]
RAW_DIR = DS["raw"]
PROC = DATA_PROCESSED / DS["folder"]
FIG = OUTPUTS_FIGURES / DS["folder"]
REP = OUTPUTS_REPORTS / DS["folder"]
for _p in (PROC, FIG, REP):
    _p.mkdir(parents=True, exist_ok=True)

# On-time window at timepoints, minutes relative to schedule (+ = late).
EARLY_MIN = -1.0
LATE_MIN = 5.0
# Seated capacity assumed for load factor (NJT MCI cruiser coach ~57 seats).
SEATS = 57

PERIODS = [  # key, label, start hour (inclusive), end hour (exclusive)
    ("early", "Early (00-06)", 0, 6),
    ("am", "AM peak (06-09)", 6, 9),
    ("mid", "Midday (09-15)", 9, 15),
    ("pm", "PM peak (15-19)", 15, 19),
    ("eve", "Evening (19-24)", 19, 24),
]
PERIOD_KEYS = [p[0] for p in PERIODS]
PERIOD_LABELS = {p[0]: p[1] for p in PERIODS}
DAYTYPES = [("weekday", "Weekday"), ("weekend", "Weekend")]

# Delay attribution along US-9 (njt_delay_causes.py). Distances in miles along the direction of travel.
DELAY_BIN_MI = 0.1        # corridor bins for "where is time lost"
DELAY_FF_PCT = 85         # unimpeded bus speed = this percentile of moving ping speeds around a bin
DELAY_FF_WINDOW_MI = 0.2  # ... taken over bins within this distance, so one stop or signal does not lower it
DELAY_SLOW_MPH = 5        # a ping at or below this speed pins the delay of its interval to the ping's position
STOP_ZONE_MI = 0.04       # delay within ~210 ft of a stop the run serves can be stop delay
STOP_LOSS_S = 15          # deceleration + acceleration time allowed on top of the APC dwell
SIGNAL_UP_MI = 0.12       # approach / queue zone upstream of a signal (~630 ft)
SIGNAL_DOWN_MI = 0.03     # start-up zone downstream of a signal (~160 ft)
DWELL_CAP_S = 900         # APC dwell above this is a layover or a clock error


def period_of(hour: pd.Series) -> pd.Series:
    """Map an hour-of-day series to a period key."""
    bins = [0] + [p[3] for p in PERIODS]
    return pd.cut(hour.astype("float64"), bins=bins, labels=PERIOD_KEYS, right=False,
                  include_lowest=True).astype("string")


def otp_class(dev_min: pd.Series) -> pd.Series:
    """early / ontime / late for a deviation-in-minutes series (NaN stays NaN)."""
    out = pd.Series(pd.NA, index=dev_min.index, dtype="string")
    out[dev_min < EARLY_MIN] = "early"
    out[dev_min.between(EARLY_MIN, LATE_MIN)] = "ontime"
    out[dev_min > LATE_MIN] = "late"
    return out


def _unwrap(apc: pd.DataFrame, time_col: str) -> pd.Series:
    """Within each trip, add 24h whenever the clock time steps back by > 12h."""
    t = apc[time_col].astype("float64")
    g = apc["trip_uid"]
    prev = t.groupby(g).ffill().groupby(g).shift()
    back = (t - prev) < -12 * 3600
    return t + back.groupby(g).cumsum() * 86400


def load_apc() -> pd.DataFrame:
    """Return the APC stop-event table with derived fields.

    Added columns:
      trip_uid, dow, weekend, daytype, hour, period
      (times unwrapped past midnight, still seconds since service-day midnight)
      dwell_sec, is_timepoint, is_first, is_last
      arr_dev_min, dep_dev_min, dev_min  (dev_min = departure deviation at the
        first stop, arrival deviation elsewhere; NaN off timepoints)
      otp  (early / ontime / late at timepoints)
      activity, load, load_factor
    """
    apc = pd.read_parquet(PROC / "apc.parquet")
    apc["trip_uid"] = apc["service_date"].dt.strftime("%Y%m%d") + "_" + apc["trip_key"].astype(str)
    apc = apc.sort_values(["trip_uid", "stop_seq"]).reset_index(drop=True)
    apc["dow"] = apc["service_date"].dt.dayofweek
    apc["weekend"] = apc["dow"] >= 5
    apc["daytype"] = np.where(apc["weekend"], "weekend", "weekday")
    for c in ("arr_time_sec", "dep_time_sec", "sched_time_sec"):
        apc[c] = _unwrap(apc, c)

    g = apc.groupby("trip_uid")
    apc["is_first"] = g.cumcount() == 0
    apc["is_last"] = g.cumcount(ascending=False) == 0
    apc["is_timepoint"] = apc["sched_time_sec"].notna()

    apc["dwell_sec"] = apc["dep_time_sec"] - apc["arr_time_sec"]
    apc["arr_dev_min"] = (apc["arr_time_sec"] - apc["sched_time_sec"]) / 60
    apc["dep_dev_min"] = (apc["dep_time_sec"] - apc["sched_time_sec"]) / 60
    apc["dev_min"] = apc["arr_dev_min"].where(~apc["is_first"], apc["dep_dev_min"])
    apc["otp"] = otp_class(apc["dev_min"])

    apc["activity"] = apc["boardings"].fillna(0) + apc["alightings"].fillna(0)
    apc["load"] = (apc["boardings"].fillna(0) - apc["alightings"].fillna(0)).groupby(apc["trip_uid"]).cumsum()
    apc["load_factor"] = apc["load"] / SEATS

    apc["hour"] = ((apc["arr_time_sec"].fillna(apc["dep_time_sec"]) // 3600) % 24)
    apc["period"] = period_of(apc["hour"])
    apc["trip_hour"] = (apc["trip_start_sec"] // 3600) % 24
    apc["trip_period"] = period_of(apc["trip_hour"])
    return apc


def build_trips(apc: pd.DataFrame) -> pd.DataFrame:
    """One row per trip with travel time, ridership and end-point OTP."""
    tp = apc[apc.is_timepoint]
    first_tp = tp.groupby("trip_uid").first()
    last_tp = tp.groupby("trip_uid").last()
    first_dep = apc.dropna(subset=["dep_time_sec"]).groupby("trip_uid")["dep_time_sec"].first()

    trips = (apc.groupby("trip_uid")
             .agg(service_date=("service_date", "first"), route=("route", "first"),
                  route_name=("route_name", "first"), direction=("direction", "first"),
                  pattern=("pattern", "first"), bus=("bus", "first"), block=("block", "first"),
                  trip_start_sec=("trip_start_sec", "first"), trip_end_sec=("trip_end_sec", "first"),
                  n_stops=("stop_seq", "size"), n_obs_stops=("arr_time_sec", "count"),
                  boardings=("boardings", "sum"), alightings=("alightings", "sum"),
                  max_load=("load", "max"), min_load=("load", "min"),
                  last_arr=("arr_time_sec", "max"), weekend=("weekend", "first"),
                  daytype=("daytype", "first"), trip_hour=("trip_hour", "first"),
                  trip_period=("trip_period", "first"))
             .reset_index())
    trips["first_dep"] = trips["trip_uid"].map(first_dep)
    trips["obs_tt_min"] = (trips["last_arr"] - trips["first_dep"]) / 60
    trips["sched_tt_min"] = trips["trip_uid"].map(
        (last_tp["sched_time_sec"] - first_tp["sched_time_sec"]) / 60)
    trips["origin_dev_min"] = trips["trip_uid"].map(first_tp["dep_dev_min"])
    trips["dest_dev_min"] = trips["trip_uid"].map(last_tp["arr_dev_min"])
    trips["origin_otp"] = otp_class(trips["origin_dev_min"])
    trips["dest_otp"] = otp_class(trips["dest_dev_min"])
    trips["obs_coverage"] = trips["n_obs_stops"] / trips["n_stops"]
    trips["tt_ok"] = (trips["obs_coverage"] >= 0.5) & trips["obs_tt_min"].between(3, 240)
    trips["start_hour"] = trips["trip_hour"].astype("Int64")
    return trips


# ------------------------------------------------------------------ metrics
def otp_summary(apc: pd.DataFrame, keys) -> pd.DataFrame:
    """Timepoint OTP and deviation statistics grouped by `keys`."""
    tp = apc[apc.is_timepoint & apc.dev_min.notna()]
    out = (tp.groupby(list(keys), observed=True)
           .agg(n=("dev_min", "size"),
                early=("otp", lambda s: (s == "early").mean()),
                ontime=("otp", lambda s: (s == "ontime").mean()),
                late=("otp", lambda s: (s == "late").mean()),
                mean_dev=("dev_min", "mean"), med_dev=("dev_min", "median"),
                p10_dev=("dev_min", lambda s: s.quantile(.10)),
                p90_dev=("dev_min", lambda s: s.quantile(.90)),
                std_dev=("dev_min", "std"))
           .reset_index())
    return out


def stop_performance(apc: pd.DataFrame, keys=("route", "direction", "stop_id")) -> pd.DataFrame:
    """Per-stop ridership, dwell and (for timepoints) OTP, grouped by `keys`."""
    keys = list(keys)
    a = apc.copy()
    a["served"] = a["activity"] > 0
    # Dwell only where it is meaningful: not a terminal, both times present, sane.
    a["dwell_ok"] = (~a.is_first & ~a.is_last & a.dwell_sec.between(0, 900))
    a["dwell_use"] = a["dwell_sec"].where(a["dwell_ok"])
    a["dwell_per_pax"] = (a["dwell_use"] / a["activity"]).where(a["activity"] > 0)
    a["is_tp_valid"] = a.is_timepoint & a.dev_min.notna()
    out = (a.groupby(keys, observed=True)
           .agg(stop_desc=("stop_desc", "first"), lat=("lat", "median"), lon=("lon", "median"),
                stop_seq=("stop_seq", "median"), n=("trip_uid", "size"),
                boardings=("boardings", "sum"), alightings=("alightings", "sum"),
                served_share=("served", "mean"),
                med_dwell_s=("dwell_use", "median"),
                mean_dwell_s=("dwell_use", "mean"),
                std_dwell_s=("dwell_use", "std"),
                p90_dwell_s=("dwell_use", lambda s: s.quantile(.90)),
                dwell_per_pax_s=("dwell_per_pax", "median"),
                avg_load_leaving=("load", "mean"), p90_load_leaving=("load", lambda s: s.quantile(.90)),
                is_timepoint=("is_timepoint", "any"), n_tp=("is_tp_valid", "sum"),
                med_dev=("dev_min", "median"),
                ontime=("otp", lambda s: (s == "ontime").mean() if s.notna().any() else np.nan),
                early=("otp", lambda s: (s == "early").mean() if s.notna().any() else np.nan),
                late=("otp", lambda s: (s == "late").mean() if s.notna().any() else np.nan))
           .reset_index())
    out["boardings_per_trip"] = out["boardings"] / out["n"]
    out["alightings_per_trip"] = out["alightings"] / out["n"]
    return out


def attach_timepoints(stops: pd.DataFrame, keys=("route", "direction", "stop_id")) -> pd.DataFrame:
    """Fold timepoint pseudo-stops onto the co-located named stop.

    The APC feed records each timepoint as its own code-named stop (e.g.
    OBRGPKRI) at the same coordinates as the real stop (OLD BRIDGE PARK/RIDE).
    The pseudo-stop carries the schedule and OTP; the named stop carries the
    ridership and dwell. This copies ontime/early/late/med_dev/n_tp from the
    pseudo-stop to the named stop with the most trips at the same location
    (within ~10 m) and drops the pseudo-stop row. Unmatched pseudo-stops stay.
    """
    s = stops.copy()
    s["_lat"] = s["lat"].round(4)
    s["_lon"] = s["lon"].round(4)
    grp = [k for k in keys if k != "stop_id"] + ["_lat", "_lon"]
    tp = s[s["n_tp"] > 0]
    named = s[s["n_tp"] == 0]
    if tp.empty or named.empty:
        return stops
    # one pseudo-stop per location: the one with the most observations
    tp_best = tp.sort_values("n_tp", ascending=False).drop_duplicates(grp)
    # one named stop per location: the one with the most trips
    target = named.sort_values("n", ascending=False).drop_duplicates(grp)[grp + ["stop_id"]]
    target = target.rename(columns={"stop_id": "_target"})
    tp_best = tp_best.merge(target, on=grp, how="inner")
    if tp_best.empty:
        return stops
    cols = ["ontime", "early", "late", "med_dev", "n_tp"]
    upd = tp_best[grp + ["_target"] + cols].rename(columns={"_target": "stop_id"})
    upd = upd.rename(columns={c: c + "_tp" for c in cols})
    s = s.merge(upd, on=grp + ["stop_id"], how="left")
    hit = s["n_tp_tp"].notna()
    for c in cols:
        s.loc[hit, c] = s.loc[hit, c + "_tp"]
    s.loc[hit, "is_timepoint"] = True
    matched_pseudo = set(map(tuple, tp_best[grp + ["stop_id"]].itertuples(index=False)))
    drop = s[grp + ["stop_id"]].apply(tuple, axis=1).isin(matched_pseudo)
    s = s[~drop].drop(columns=["_lat", "_lon"] + [c + "_tp" for c in cols])
    return s.reset_index(drop=True)


def load_profiles(apc: pd.DataFrame, extra_keys=(), min_trips: int = 20) -> pd.DataFrame:
    """Average / p90 load by stop sequence for each route-direction-pattern
    (optionally further split by `extra_keys`, e.g. trip_period)."""
    keys = ["route", "direction", "pattern", *extra_keys]
    n_trips = apc.groupby(keys, observed=True)["trip_uid"].nunique().rename("trips")
    prof = (apc.groupby(keys + ["stop_seq"], observed=True)
            .agg(stop_id=("stop_id", "first"), stop_desc=("stop_desc", "first"),
                 lat=("lat", "median"), lon=("lon", "median"), n=("trip_uid", "size"),
                 mean_on=("boardings", "mean"), mean_off=("alightings", "mean"),
                 mean_load=("load", "mean"), p90_load=("load", lambda s: s.quantile(.90)),
                 max_load=("load", "max"))
            .reset_index()
            .merge(n_trips.reset_index(), on=keys))
    prof = prof[prof.trips >= min_trips].copy()
    prof["mean_load_factor"] = prof["mean_load"] / SEATS
    return prof
