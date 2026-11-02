"""Bus travel time vs general traffic (INRIX) on the same road segments.

For every matched bus run (njt_run_profiles.py) and every INRIX TMC segment
in the run's direction, the time the bus entered and left the segment is
interpolated from its AVL pings (positions on the corridor reference
chainage). That gives the bus's travel time over exactly the INRIX segment,
including any stop dwell inside it, and the stopped time (pings <= 2 mph).
The INRIX reading of the same 15-minute slot (slot containing the midpoint
of the traversal, same date) is the general-traffic travel time.

Reads  data/processed/inrix/segments.geojson   (inrix_prep.py: pos_a, pos_b, direction)
       data/processed/inrix/readings.parquet   (inrix_prep.py: id, ts, tt_sec, spd)
       data/processed/<dataset>/corr_runs.parquet, corr_run_pings.parquet
Writes data/processed/<dataset>/inrix_bus_pairs.parquet  one row per run x segment
       data/processed/<dataset>/inrix_bus_agg.parquet    per segment x route x day type x period / hour
       data/processed/<dataset>/inrix_bus_runs.parquet   one row per run (sums over matched segments)
       outputs/reports/<dataset>/inrix_bus_pairs.csv, inrix_bus_agg.csv

Day types: all / weekday / weekend / mon .. sun. Periods: all, the five NJT
periods, and h00 .. h23 (hour the bus entered the segment) so the dashboard
can combine hours. Route 0 = all routes.
"""

import json
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from njt_common import PERIOD_KEYS, PROC, REP, period_of  # noqa: E402
from paths import DATA_PROCESSED  # noqa: E402

INRIX = DATA_PROCESSED / "inrix"
MAX_GAP_S = 120          # ping gap at a boundary crossing must be at most this
DETOUR_MI = 0.1          # pings between entry and exit may not stray beyond the segment by more than this
MIN_N = 3                # aggregate rows need at least this many traversals
DOW = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
DAYTYPES = ("all", "weekday", "weekend") + DOW


def log(*a):
    print(*a, flush=True)


def crossing(p, t, x, i0, down):
    """First index i >= i0 where the position series crosses x (upwards, or downwards if `down`).

    Returns (index, interpolated time) or (None, None).
    """
    a, b = p[i0:-1], p[i0 + 1:]
    hit = np.where((a > x) & (b <= x))[0] if down else np.where((a < x) & (b >= x))[0]
    if not len(hit):
        return None, None
    i = int(hit[0]) + i0
    if t[i + 1] - t[i] > MAX_GAP_S or p[i + 1] == p[i]:
        return None, None
    return i, t[i] + (x - p[i]) / (p[i + 1] - p[i]) * (t[i + 1] - t[i])


def main():
    t0 = time.time()
    geo = json.loads((INRIX / "segments.geojson").read_text(encoding="utf-8"))
    segs = [f["properties"] for f in geo["features"] if f["properties"].get("pos_a") is not None]
    log(f"INRIX segments with road positions: {len(segs)} of {len(geo['features'])}")
    runs = pd.read_parquet(PROC / "corr_runs.parquet")
    rp = pd.read_parquet(PROC / "corr_run_pings.parquet", columns=["trip_uid", "ts", "pos_mi", "speed_mph", "moving"]).sort_values(["trip_uid", "ts"])
    log(f"runs {len(runs):,} | run pings {len(rp):,}")
    groups = {k: g for k, g in rp.groupby("trip_uid", sort=False)}
    by_dir = {d: [s for s in segs if s["direction"] == d] for d in ("Northbound", "Southbound")}

    rows = []
    for r in runs.itertuples(index=False):
        g = groups.get(r.trip_uid)
        if g is None or len(g) < 3:
            continue
        p = g.pos_mi.to_numpy(float); t = g.ts.to_numpy("datetime64[ns]").astype("int64") / 1e9; mv = g.moving.to_numpy(bool)
        down = r.dir == "Southbound"
        for s in by_dir.get(r.dir, []):
            lo, hi = min(s["pos_a"], s["pos_b"]), max(s["pos_a"], s["pos_b"])
            first, second = (hi, lo) if down else (lo, hi)
            i_in, t_in = crossing(p, t, first, 0, down)
            if i_in is None:
                continue
            i_out, t_out = crossing(p, t, second, i_in, down)
            if i_out is None or t_out <= t_in:
                continue
            inside = p[i_in + 1:i_out + 1]
            if len(inside) and (inside.min() < lo - DETOUR_MI or inside.max() > hi + DETOUR_MI):
                continue
            # stopped seconds: ping intervals fully inside the traversal whose first ping was not moving
            stopped = 0.0
            for i in range(i_in + 1, i_out):
                if not mv[i]:
                    stopped += t[i + 1] - t[i]
            rows.append((r.trip_uid, s["id"], t_in, t_out, stopped, int(i_out - i_in)))
    pairs = pd.DataFrame(rows, columns=["trip_uid", "tmc", "t_in", "t_out", "stopped_s", "n_pings"])
    log(f"run x segment traversals: {len(pairs):,} from {pairs.trip_uid.nunique():,} runs")

    seg_df = pd.DataFrame(segs)[["id", "direction", "length_mi", "label"]].rename(columns={"id": "tmc"})
    pairs = pairs.merge(seg_df, on="tmc").merge(runs[["trip_uid", "service_date", "route", "direction", "dir", "bus", "daytype"]], on="trip_uid")
    pairs["t_in"] = pd.to_datetime(pairs.t_in, unit="s"); pairs["t_out"] = pd.to_datetime(pairs.t_out, unit="s")
    pairs["bus_s"] = (pairs.t_out - pairs.t_in).dt.total_seconds().round(1)
    pairs["bus_mov_s"] = (pairs.bus_s - pairs.stopped_s).clip(lower=1).round(1)
    pairs["stopped_s"] = pairs.stopped_s.round(1)
    pairs["bus_mph"] = (pairs.length_mi / (pairs.bus_s / 3600)).round(1)
    pairs["bus_mov_mph"] = (pairs.length_mi / (pairs.bus_mov_s / 3600)).round(1)
    mid = pairs.t_in + (pairs.t_out - pairs.t_in) / 2
    pairs["ts_bin"] = mid.dt.floor("15min")
    pairs["hour"] = pairs.t_in.dt.hour.astype(int)
    pairs["bin"] = (pairs.t_in.dt.hour * 4 + pairs.t_in.dt.minute // 15).astype(int)
    pairs["dow"] = pd.to_datetime(pairs.service_date).dt.dayofweek.astype(int)     # service date, like daytype
    pairs["period"] = period_of(pairs.hour)
    pairs["direction_bus"] = pairs.direction_y
    pairs = pairs.drop(columns=["direction_y"]).rename(columns={"direction_x": "inrix_direction"})

    rd = pd.read_parquet(INRIX / "readings.parquet").rename(columns={"id": "tmc", "ts": "ts_bin", "tt_sec": "inrix_s", "spd": "inrix_mph"})
    pairs = pairs.merge(rd, on=["tmc", "ts_bin"], how="left")
    matched = pairs.inrix_s.notna()
    log(f"INRIX reading for the same 15-min slot: {matched.mean():.1%} of traversals ({(~matched).sum():,} without)")
    pairs["inrix_s"] = pairs.inrix_s.round(1)
    pairs["ratio"] = (pairs.bus_s / pairs.inrix_s).round(3)
    pairs["ratio_mov"] = (pairs.bus_mov_s / pairs.inrix_s).round(3)
    cols = ["trip_uid", "service_date", "route", "direction_bus", "dir", "bus", "daytype", "dow", "period", "hour", "bin", "tmc", "label", "length_mi",
            "t_in", "t_out", "n_pings", "bus_s", "stopped_s", "bus_mov_s", "bus_mph", "bus_mov_mph", "ts_bin", "inrix_s", "inrix_mph", "ratio", "ratio_mov"]
    pairs = pairs[cols].rename(columns={"direction_bus": "direction"})
    pairs.to_parquet(PROC / "inrix_bus_pairs.parquet", index=False)
    pairs.to_csv(REP / "inrix_bus_pairs.csv", index=False)

    # ---- per run: sums over segments that have an INRIX reading
    pm = pairs[pairs.inrix_s.notna()]
    per_run = (pm.groupby(["trip_uid", "service_date", "route", "direction", "dir", "bus", "daytype", "dow"], observed=True)
               .agg(n_segs=("tmc", "size"), miles=("length_mi", "sum"), bus_s=("bus_s", "sum"), stopped_s=("stopped_s", "sum"), inrix_s=("inrix_s", "sum"),
                    hour=("hour", "min")).reset_index())
    per_run["ratio"] = (per_run.bus_s / per_run.inrix_s).round(3)
    per_run["ratio_mov"] = ((per_run.bus_s - per_run.stopped_s) / per_run.inrix_s).round(3)
    per_run["period"] = period_of(per_run.hour)
    per_run.to_parquet(PROC / "inrix_bus_runs.parquet", index=False)
    log(f"runs with a comparison: {len(per_run):,} · median bus / traffic ratio {per_run.ratio.median():.2f} (moving only {per_run.ratio_mov.median():.2f})")

    # ---- aggregates: segment x route (0 = all) x day type x period / hour
    def agg(g):
        return pd.Series({"n": len(g), "trips": g.trip_uid.nunique(), "bus_med_s": g.bus_s.median(), "bus_p25_s": g.bus_s.quantile(.25), "bus_p75_s": g.bus_s.quantile(.75),
                          "bus_mov_med_s": g.bus_mov_s.median(), "stopped_share": g.stopped_s.sum() / g.bus_s.sum(),
                          "inrix_med_s": g.inrix_s.median(), "inrix_mph": g.inrix_mph.median(), "ratio_med": g.ratio.median(), "ratio_mov_med": g.ratio_mov.median()})

    def frames(df, route):
        out = []
        for dt in DAYTYPES:
            h = df if dt == "all" else df[df.daytype == dt] if dt in ("weekday", "weekend") else df[df.dow == DOW.index(dt)]
            if len(h) < MIN_N:
                continue
            for pk in ["all", *PERIOD_KEYS]:
                hh = h if pk == "all" else h[h.period == pk]
                if len(hh) < MIN_N:
                    continue
                a = hh.groupby("tmc").apply(agg, include_groups=False).reset_index()
                a["daytype"] = dt; a["period"] = pk; a["route"] = route
                out.append(a)
            a = hh = h.groupby(["tmc", "hour"]).apply(agg, include_groups=False).reset_index()
            a["period"] = "h" + a.hour.astype(int).astype(str).str.zfill(2); a["daytype"] = dt; a["route"] = route
            out.append(a.drop(columns=["hour"]))
        return out

    parts = frames(pm, 0)
    for rt, g in pm.groupby("route"):
        parts += frames(g, int(rt))
    aggd = pd.concat(parts, ignore_index=True)
    aggd = aggd[aggd.n >= MIN_N].merge(seg_df[["tmc", "direction", "length_mi"]], on="tmc")
    aggd["bus_mph"] = aggd.length_mi / (aggd.bus_med_s / 3600)
    aggd["bus_mov_mph"] = aggd.length_mi / (aggd.bus_mov_med_s / 3600)
    aggd = aggd[["tmc", "direction", "route", "daytype", "period", "n", "trips", "bus_med_s", "bus_p25_s", "bus_p75_s", "bus_mov_med_s", "bus_mph", "bus_mov_mph",
                 "stopped_share", "inrix_med_s", "inrix_mph", "ratio_med", "ratio_mov_med"]]
    aggd.to_parquet(PROC / "inrix_bus_agg.parquet", index=False)
    aggd.to_csv(REP / "inrix_bus_agg.csv", index=False)
    top = aggd[(aggd.route == 0) & (aggd.daytype == "weekday") & (aggd.period == "all")].sort_values("ratio_med", ascending=False)
    log(f"aggregate rows: {len(aggd):,} -> {PROC / 'inrix_bus_agg.parquet'}")
    log("weekday, all hours, all routes: bus / traffic ratio per segment (top 8):")
    log(top[["tmc", "direction", "n", "bus_med_s", "inrix_med_s", "ratio_med", "ratio_mov_med", "stopped_share"]].head(8).to_string(index=False))
    log(f"done in {time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()
