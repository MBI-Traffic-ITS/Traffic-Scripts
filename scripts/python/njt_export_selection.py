"""Export travel times and raw AVL pings for a segment selection made in the
dashboard's US-9 corridor tab.

In the dashboard, select segments (or a stop-to-stop span), then click
"Download selection JSON". Run:

    python scripts/python/njt_export_selection.py path/to/selection.json [--name my_selection]

Outputs (outputs/reports/<dataset>/selections/<name>_*.csv):
    segment_times     one row per trip per selected link (date, route, bus, departure, seconds, miles, mph)
    summary_by_route  per route x link: n, mean, median, p25, p75, p90, min, max
    trip_totals       per trip that traverses the whole selection: total seconds, miles, mph
    pings             every corridor AVL ping inside the selected links (needs njt_corridor_pings.py)
    ping_summary      pings per link x day type x period with median speed
"""

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from njt_common import DATASET, PROC, REP  # noqa: E402

OUT = REP / "selections"


def log(*a):
    print(*a, flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("selection", help="selection JSON downloaded from the dashboard")
    ap.add_argument("--name", default=None, help="output file prefix (default: from the JSON file name)")
    ap.add_argument("--tolerance-mi", type=float, default=0.03)
    args = ap.parse_args()
    sel = json.loads(Path(args.selection).read_text(encoding="utf-8"))
    if sel.get("dataset") and sel["dataset"] != DATASET:
        raise SystemExit(f"selection.json was made on the {sel['dataset']} dashboard but NJT_DATASET={DATASET}; "
                         f"re-run with NJT_DATASET={sel['dataset']} so the loc ids match")
    name = args.name or Path(args.selection).stem
    OUT.mkdir(parents=True, exist_ok=True)

    loc = pd.read_parquet(PROC / "corr_locs.parquet").set_index("loc_id")
    seg = pd.read_parquet(PROC / "corr_segments.parquet")
    f = sel.get("filters", {})
    if f.get("route") not in (None, "all"):
        seg = seg[seg.route == int(f["route"])]
    if f.get("day") not in (None, "all"):
        seg = seg[seg.daytype == f["day"]]
    if f.get("period") not in (None, "all"):
        seg = seg[seg.period == f["period"]]

    mode = sel.get("mode", "links")
    if mode == "links":
        links = [(int(a), int(b)) for a, b in sel["links"]]
        keys = set(links)
        seg = seg[[(a, b) in keys for a, b in zip(seg.from_loc, seg.to_loc)]].copy()
        dirs = seg.dir.unique().tolist()
    else:  # span
        sp = sel["span"]
        a, b, d = float(sp["from_pos"]), float(sp["to_pos"]), sp["dir"]
        lo, hi = min(a, b) - args.tolerance_mi, max(a, b) + args.tolerance_mi
        seg = seg[(seg.dir == d) & (np.minimum(seg.from_pos, seg.to_pos) >= lo) & (np.maximum(seg.from_pos, seg.to_pos) <= hi)].copy()
        links = sorted(set(zip(seg.from_loc, seg.to_loc)))
        dirs = [d]
    if seg.empty:
        log("no segments match this selection and filters"); return
    seg["from_desc"] = seg.from_loc.map(loc.stop_desc); seg["to_desc"] = seg.to_loc.map(loc.stop_desc)
    cols = ["trip_uid", "service_date", "route", "direction", "dir", "pattern", "daytype", "period", "hour", "from_loc", "from_desc",
            "to_loc", "to_desc", "seg_s", "seg_mi", "mph", "load", "to_dwell_s"]
    seg[cols].sort_values(["service_date", "trip_uid", "from_loc"]).to_csv(OUT / f"{name}_segment_times.csv", index=False)

    summ = (seg.groupby(["route", "dir", "from_loc", "from_desc", "to_loc", "to_desc"], observed=True)
            .agg(n=("seg_s", "size"), trips=("trip_uid", "nunique"), mi=("seg_mi", "median"), mean_s=("seg_s", "mean"),
                 median_s=("seg_s", "median"), p25_s=("seg_s", lambda s: s.quantile(.25)), p75_s=("seg_s", lambda s: s.quantile(.75)),
                 p90_s=("seg_s", lambda s: s.quantile(.9)), min_s=("seg_s", "min"), max_s=("seg_s", "max"), med_mph=("mph", "median"))
            .reset_index().round(1))
    summ.to_csv(OUT / f"{name}_summary_by_route.csv", index=False)

    # trips that cover the whole selection
    if mode == "links":
        need = len(links)
        per_trip = seg.groupby("trip_uid").agg(n_links=("from_loc", "size"), total_s=("seg_s", "sum"), mi=("seg_mi", "sum"),
                                                route=("route", "first"), direction=("direction", "first"), dir=("dir", "first"),
                                                service_date=("service_date", "first"), daytype=("daytype", "first"),
                                                period=("period", "first"), start_hour=("hour", "min"))
        tot = per_trip[per_trip.n_links == need].copy()
    else:
        span_mi = abs(float(sel["span"]["to_pos"]) - float(sel["span"]["from_pos"]))
        seg["_lo"] = np.minimum(seg.from_pos, seg.to_pos); seg["_hi"] = np.maximum(seg.from_pos, seg.to_pos)
        per_trip = seg.groupby("trip_uid").agg(total_s=("seg_s", "sum"), mi=("seg_mi", "sum"), lo=("_lo", "min"), hi=("_hi", "max"),
                                                route=("route", "first"), direction=("direction", "first"), dir=("dir", "first"),
                                                service_date=("service_date", "first"), daytype=("daytype", "first"),
                                                period=("period", "first"), start_hour=("hour", "min"))
        per_trip["span_covered_mi"] = per_trip.hi - per_trip.lo
        tot = per_trip[per_trip.span_covered_mi >= 0.9 * span_mi].drop(columns=["lo", "hi"]).copy()
    tot["mph"] = tot.mi / (tot.total_s / 3600)
    tot.reset_index().round(2).to_csv(OUT / f"{name}_trip_totals.csv", index=False)

    log(f"selection: {mode}, {len(links)} links, dirs {dirs}")
    log(f"segment rows {len(seg):,} | trips covering whole selection {len(tot):,} | "
        f"median total {tot.total_s.median() / 60:.1f} min over {tot.mi.median():.2f} mi" if len(tot) else "no full traversals")

    # pings
    pp = PROC / "corr_pings.parquet"
    if pp.exists():
        pings = pd.read_parquet(pp)
        if f.get("day") not in (None, "all"):
            pings = pings[pings.daytype == f["day"]]
        if f.get("period") not in (None, "all"):
            pings = pings[pings.period == f["period"]]
        mask = np.zeros(len(pings), dtype=bool)
        link_rows = []
        for a, b in links:
            d = "Northbound" if loc.pos_mi[b] > loc.pos_mi[a] else "Southbound"
            lo, hi = sorted((loc.pos_mi[a], loc.pos_mi[b]))
            m = (pings.dir == d) & pings.pos_mi.between(lo, hi)
            mask |= m.values
            sub = pings[m]
            for (dt, pk), g in sub.groupby(["daytype", "period"], observed=True):
                mv = g[g.moving]
                link_rows.append([a, loc.stop_desc[a], b, loc.stop_desc[b], d, dt, pk, len(g), g.vehicle.nunique(),
                                  mv.speed_mph.median() if len(mv) else np.nan, 1 - g.moving.mean()])
        out = pings[mask].sort_values(["vehicle", "ts"])
        out.to_csv(OUT / f"{name}_pings.csv", index=False)
        pd.DataFrame(link_rows, columns=["from_loc", "from_desc", "to_loc", "to_desc", "dir", "daytype", "period", "pings", "vehicles",
                                         "median_moving_mph", "stopped_share"]).round(2).to_csv(OUT / f"{name}_ping_summary.csv", index=False)
        log(f"pings inside selection: {len(out):,}")
    else:
        log("corr_pings.parquet not found; run njt_corridor_pings.py for raw ping export")
    log("outputs ->", OUT)


if __name__ == "__main__":
    main()
