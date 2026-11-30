"""Where and why buses lose time on US-9: delay at bus stops vs signalised
intersections vs in between, per run, from the AVL pings.

Method (definitions in njt_common.py)
  1. Unimpeded bus speed per direction and 0.1 mi bin: the 85th percentile of
     moving ping speeds within 0.2 mi. Delay is measured against the bus's own
     free run, not against cars.
  2. Every pair of consecutive pings of a run is an interval. Its delay is the
     time it took minus the time at the unimpeded speed (never negative).
  3. The delay is placed where the bus was slow: at the slower ping when that
     ping is at or below 5 mph (stopped or crawling), otherwise anywhere in the
     interval.
  4. Cause, in this order:
       stop     the place is within 210 ft of a stop the run serves and the APC
                recorded a dwell there: up to dwell + 15 s (braking and pulling
                away) per stop visit is stop delay;
       signal   whatever is left, when the place is in a signal's approach zone
                (630 ft before to 160 ft after the stop line);
       between  everything else: queues beyond the approach zone, slow traffic,
                turning traffic, driveways.
     A stop next to a signal therefore splits by the APC dwell: time beyond the
     dwell is charged to the signal.

Reads  data/processed/<dataset>/corr_runs.parquet, corr_run_pings.parquet  (njt_run_profiles.py)
       data/processed/<dataset>/corr_segments.parquet, corr_locs.parquet    (njt_corridor.py)
       data/external/us9_signals.geojson                                    (njt_us9_signals.py)
       data/processed/inrix/segments.geojson, <dataset>/inrix_bus_pairs.parquet  (optional)
Writes data/processed/<dataset>/delay_events.parquet   one row per interval with delay
       data/processed/<dataset>/delay_{bins,signals,stops,tmc}.parquet   additive tables:
           sums per route x weekday/weekend x corridor entry hour x direction x (bin | signal | stop | TMC)
       data/processed/<dataset>/delay_meta.json          parameters, unimpeded speeds, signal and stop lists
       outputs/reports/<dataset>/delay_hotspots.csv, delay_summary.csv

Everything is additive (seconds and run counts), so the dashboard can combine
routes, day types and hours and divide once: seconds lost per run.
"""

import json
import sys
import time
from bisect import bisect_left
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from njt_common import (DELAY_BIN_MI, DELAY_FF_PCT, DELAY_FF_WINDOW_MI, DELAY_SLOW_MPH, DWELL_CAP_S, PROC, REP,  # noqa: E402
                        SIGNAL_DOWN_MI, SIGNAL_UP_MI, STOP_LOSS_S, STOP_ZONE_MI)
from paths import DATA_EXTERNAL, DATA_PROCESSED  # noqa: E402

SIGNALS = DATA_EXTERNAL / "us9_signals.geojson"
INRIX = DATA_PROCESSED / "inrix"
MAX_GAP_S = 120          # longer ping gaps are not intervals (bus left the road, or the feed dropped)
MAX_MPH = 80
FF_MIN, FF_MAX = 15.0, 60.0
MIN_DELAY_S = 1.0
DIRS = ("Northbound", "Southbound")
KEYS = ["route", "wk", "hour", "dir"]


def log(*a):
    print(*a, flush=True)


def unimpeded_speed(rp, nbins):
    """mph per direction and bin: percentile of moving ping speeds within the window."""
    out = {}
    w = int(round(DELAY_FF_WINDOW_MI / DELAY_BIN_MI))
    for d in DIRS:
        g = rp[(rp.dir == d) & (rp.speed_mph > 2) & (rp.speed_mph <= MAX_MPH)]
        b = g.bin.to_numpy(); v = g.speed_mph.to_numpy()
        order = np.argsort(b); b, v = b[order], v[order]
        ff = np.full(nbins, np.nan)
        for i in range(nbins):
            lo, hi = np.searchsorted(b, i - w), np.searchsorted(b, i + w, "right")
            if hi - lo >= 50:
                ff[i] = np.percentile(v[lo:hi], DELAY_FF_PCT)
        ok = ~np.isnan(ff)
        if ok.any():
            ff = np.interp(np.arange(nbins), np.flatnonzero(ok), ff[ok])
        out[d] = np.clip(ff, FF_MIN, FF_MAX)
    return out


def main():
    t_start = time.time()
    if not SIGNALS.exists():
        raise SystemExit("data/external/us9_signals.geojson not found; run njt_us9_signals.py first")
    runs = pd.read_parquet(PROC / "corr_runs.parquet")
    rp = pd.read_parquet(PROC / "corr_run_pings.parquet", columns=["trip_uid", "ts", "pos_mi", "speed_mph"]).sort_values(["trip_uid", "ts"])
    rp = rp.merge(runs[["trip_uid", "dir"]], on="trip_uid")
    nbins = int(np.ceil(rp.pos_mi.max() / DELAY_BIN_MI)) + 1
    rp["bin"] = np.floor(rp.pos_mi / DELAY_BIN_MI).astype(int)
    ff = unimpeded_speed(rp, nbins)
    log(f"runs {len(runs):,} | pings {len(rp):,} | unimpeded speed NB median {np.median(ff['Northbound']):.0f} mph, SB {np.median(ff['Southbound']):.0f} mph")

    # ---- features: signals per direction, stops per run (with the APC dwell of that visit)
    sig = [f["properties"] | {"lon": f["geometry"]["coordinates"][0], "lat": f["geometry"]["coordinates"][1]}
           for f in json.loads(SIGNALS.read_text(encoding="utf-8"))["features"]]
    locs = pd.read_parquet(PROC / "corr_locs.parquet")
    locs = locs[locs.in_corr & locs.on_us9].set_index("loc_id")
    cs = pd.read_parquet(PROC / "corr_segments.parquet", columns=["trip_uid", "to_loc", "to_dwell_s"]).dropna(subset=["to_loc"])
    cs["to_loc"] = cs.to_loc.astype(int)
    cs = cs[cs.to_loc.isin(locs.index) & cs.trip_uid.isin(runs.trip_uid)]
    cs["dwell"] = cs.to_dwell_s.fillna(0).clip(0, DWELL_CAP_S)
    cs = cs.groupby(["trip_uid", "to_loc"], as_index=False).dwell.max()
    cs["pos"] = cs.to_loc.map(locs.pos_mi)
    stops_by_trip = {k: g for k, g in cs.groupby("trip_uid", sort=False)}

    # unnamed OSM signals take the nearest INRIX intersection label, else the nearest stop name
    inrix_segs = []
    if (INRIX / "segments.geojson").exists():
        inrix_segs = [f["properties"] for f in json.loads((INRIX / "segments.geojson").read_text(encoding="utf-8"))["features"]
                      if f["properties"].get("pos_a") is not None]
    for s in sig:
        if s["named"]:
            continue
        cand = [(abs(min(x["pos_a"], x["pos_b"]) - s["pos_mi"]), x["label"].title()) for x in inrix_segs] + \
               [(abs(max(x["pos_a"], x["pos_b"]) - s["pos_mi"]), x["label"].title()) for x in inrix_segs]
        best = min(cand, default=(9, ""))
        if best[0] <= 0.12:
            s["name"] = best[1]
        else:
            near = (locs.pos_mi - s["pos_mi"]).abs()
            if near.min() <= 0.1:
                s["name"] = "near " + str(locs.stop_desc[near.idxmin()]).title()

    # ---- intervals and attribution, run by run
    ev = []          # trip, pos, dt, unimpeded, d_stop, d_sig, d_mid, sig_id, loc_id
    passes_bin = []  # trip, bin
    passes_sig = []  # trip, sig_id
    passes_stop = []  # trip, loc_id, dwell
    entry_hour = {}
    groups = {k: g for k, g in rp.groupby("trip_uid", sort=False)}
    for r in runs.itertuples(index=False):
        g = groups.get(r.trip_uid)
        if g is None or len(g) < 3:
            continue
        sgn = 1.0 if r.dir == "Northbound" else -1.0
        s = g.pos_mi.to_numpy(float) * sgn
        t = g.ts.to_numpy("datetime64[ns]").astype("int64") / 1e9
        v = g.speed_mph.fillna(0).to_numpy(float)
        entry_hour[r.trip_uid] = int(g.ts.iloc[0].hour)
        dt = np.diff(t); ds = np.diff(s)
        ok = (dt > 0) & (dt <= MAX_GAP_S) & (ds >= -0.03) & (ds <= dt * MAX_MPH / 3600 + 0.02)
        ds = np.clip(ds, 0, None)
        mid = (s[:-1] + s[1:]) / 2 * sgn
        vff = ff[r.dir][np.clip(np.floor(mid / DELAY_BIN_MI).astype(int), 0, nbins - 1)]
        unimp = ds / vff * 3600
        delay = np.clip(dt - unimp, 0, None)

        dkey = "NB" if r.dir == "Northbound" else "SB"
        sg = sorted((x["pos_mi"] * sgn, x["sig_id"]) for x in sig if dkey in x["dirs"])
        sg_s = [a for a, _ in sg]
        st = stops_by_trip.get(r.trip_uid)
        if st is not None:
            o = np.argsort(st.pos.to_numpy() * sgn)
            st_s = (st.pos.to_numpy() * sgn)[o].tolist(); st_id = st.to_loc.to_numpy()[o].tolist()
            budget = [(w + STOP_LOSS_S) if w > 0 else 0.0 for w in st.dwell.to_numpy()[o]]
            st_dw = st.dwell.to_numpy()[o].tolist()
        else:
            st_s, st_id, budget, st_dw = [], [], [], []

        covered = np.zeros(nbins, bool)
        legs = []                      # contiguous covered stretches (travel coordinate)
        for i in np.flatnonzero(ok):
            a, b = s[i], s[i + 1] if s[i + 1] > s[i] else s[i]
            lo_b, hi_b = sorted((int(a * sgn // DELAY_BIN_MI), int(b * sgn // DELAY_BIN_MI)))
            covered[max(lo_b, 0):min(hi_b, nbins - 1) + 1] = True
            if legs and abs(legs[-1][1] - a) < 1e-9:
                legs[-1][1] = b
            else:
                legs.append([a, b])
            d = float(delay[i])
            if d < MIN_DELAY_S:
                continue
            slow = min(v[i], v[i + 1]) <= DELAY_SLOW_MPH
            anchor = s[i] if v[i] <= v[i + 1] else s[i + 1]
            lo, hi = (anchor, anchor) if slow else (a, b)
            d_stop = 0.0; loc_hit = -1
            k = bisect_left(st_s, lo - STOP_ZONE_MI)
            while k < len(st_s) and st_s[k] <= hi + STOP_ZONE_MI and d - d_stop > 0:
                take = min(d - d_stop, budget[k])
                if take > 0:
                    budget[k] -= take; d_stop += take
                    if loc_hit < 0:
                        loc_hit = st_id[k]
                k += 1
            rest = d - d_stop
            d_sig = 0.0; sig_hit = -1
            if rest > 0:
                # all signals whose zone overlaps [lo, hi]; pick the one closest to the anchor so paired signals do not steal delay from each other
                k0 = bisect_left(sg_s, lo - SIGNAL_DOWN_MI)
                k1 = bisect_left(sg_s, hi + SIGNAL_UP_MI + 1e-9)
                if k0 < k1:
                    anchor_pos = (lo + hi) / 2
                    best = min(range(k0, k1), key=lambda j: abs(sg_s[j] - anchor_pos))
                    d_sig = rest; sig_hit = sg[best][1]
            ev.append((r.trip_uid, anchor * sgn, float(dt[i]), float(unimp[i]), d_stop, d_sig, rest - d_sig, sig_hit, loc_hit))
        passes_bin += [(r.trip_uid, int(b)) for b in np.flatnonzero(covered)]
        for a, b in legs:
            # widen to the same zone the attribution uses so a signal that received d_sig is always counted as "passed" too (keeps n >= n_delayed below)
            i0 = bisect_left(sg_s, a - SIGNAL_DOWN_MI); i1 = bisect_left(sg_s, b + SIGNAL_UP_MI + 1e-9)
            passes_sig += [(r.trip_uid, sg[k][1]) for k in range(i0, i1)]
            i0 = bisect_left(st_s, a - STOP_ZONE_MI); i1 = bisect_left(st_s, b + STOP_ZONE_MI)
            passes_stop += [(r.trip_uid, st_id[k], st_dw[k]) for k in range(i0, i1)]

    ev = pd.DataFrame(ev, columns=["trip_uid", "pos_mi", "dt_s", "unimpeded_s", "d_stop", "d_sig", "d_mid", "sig_id", "loc_id"])
    meta_run = runs[["trip_uid", "service_date", "route", "direction", "dir", "daytype"]].copy()
    meta_run["hour"] = meta_run.trip_uid.map(entry_hour)
    meta_run = meta_run.dropna(subset=["hour"])
    meta_run["hour"] = meta_run.hour.astype(int)
    meta_run["wk"] = (meta_run.daytype == "weekday").astype(int)
    ev = ev.merge(meta_run[["trip_uid", "route", "dir", "wk", "hour", "service_date"]], on="trip_uid")
    ev["bin"] = np.floor(ev.pos_mi / DELAY_BIN_MI).astype(int)
    ev.to_parquet(PROC / "delay_events.parquet", index=False)
    tot = ev[["d_stop", "d_sig", "d_mid"]].sum()
    n_runs = ev.trip_uid.nunique()
    log(f"delay intervals {len(ev):,} from {n_runs:,} runs | per run: stops {tot.d_stop / n_runs / 60:.1f} min, signals {tot.d_sig / n_runs / 60:.1f} min, "
        f"between {tot.d_mid / n_runs / 60:.1f} min | shares {tot.d_stop / tot.sum():.0%} / {tot.d_sig / tot.sum():.0%} / {tot.d_mid / tot.sum():.0%}")

    def with_keys(df):
        return df.merge(meta_run[["trip_uid", "route", "wk", "hour", "dir"]], on="trip_uid")

    # ---- bins: runs passing and seconds lost by cause
    pb = with_keys(pd.DataFrame(passes_bin, columns=["trip_uid", "bin"])).groupby(KEYS + ["bin"]).size().rename("n")
    eb = ev.groupby(KEYS + ["bin"])[["d_stop", "d_sig", "d_mid"]].sum()
    bins = pb.to_frame().join(eb, how="left").fillna(0).reset_index()
    bins.to_parquet(PROC / "delay_bins.parquet", index=False)

    # ---- signals: runs through the signal, runs delayed there (>= 10 s), seconds
    ps = with_keys(pd.DataFrame(passes_sig, columns=["trip_uid", "sig_id"]).drop_duplicates()).groupby(KEYS + ["sig_id"]).size().rename("n")
    es = ev[ev.sig_id >= 0].groupby(["trip_uid", "sig_id"], as_index=False).d_sig.sum()
    es["hit"] = (es.d_sig >= 10).astype(int)
    es = with_keys(es).groupby(KEYS + ["sig_id"]).agg(d_sig=("d_sig", "sum"), n_delayed=("hit", "sum"))
    sigs = ps.to_frame().join(es, how="outer").fillna(0).reset_index()
    # keep n = runs that physically passed the signal (or whose zone overlapped it; same thing after the widening above).
    # Clamp n_delayed to n so that share_delayed stays in [0, 1] even if a signal rounds up by one through two different legs of the same run.
    sigs["n_delayed"] = np.minimum(sigs.n_delayed, sigs.n)
    sigs.to_parquet(PROC / "delay_signals.parquet", index=False)

    # ---- stops: runs serving the stop, runs with an APC dwell, seconds of stop delay and of APC dwell
    pst = pd.DataFrame(passes_stop, columns=["trip_uid", "loc_id", "dwell"]).drop_duplicates(["trip_uid", "loc_id"])
    pst["dwelled"] = (pst.dwell > 0).astype(int)
    pst = with_keys(pst).groupby(KEYS + ["loc_id"]).agg(n=("trip_uid", "size"), n_dwell=("dwelled", "sum"), apc_dwell=("dwell", "sum"))
    est = ev[ev.loc_id >= 0].groupby(KEYS + ["loc_id"]).d_stop.sum()
    stp = pst.join(est, how="left").fillna(0).reset_index()
    stp.to_parquet(PROC / "delay_stops.parquet", index=False)

    # ---- INRIX segments: bus time, delay by cause and the INRIX time of the same 15-minute slot, per traversal
    tmc_ids = []
    if inrix_segs and (PROC / "inrix_bus_pairs.parquet").exists():
        pairs = pd.read_parquet(PROC / "inrix_bus_pairs.parquet", columns=["trip_uid", "tmc", "bus_s", "inrix_s"]).dropna(subset=["inrix_s"])
        seg_df = pd.DataFrame(inrix_segs)
        seg_df["lo"] = seg_df[["pos_a", "pos_b"]].min(axis=1); seg_df["hi"] = seg_df[["pos_a", "pos_b"]].max(axis=1)
        ev["tmc"] = None
        for d in DIRS:
            sd = seg_df[seg_df.direction == d].sort_values("lo")
            m = ev.dir == d
            if sd.empty or not m.any():                                       # no TMCs in this direction, or no events: nothing to assign
                continue
            k = np.searchsorted(sd.lo.to_numpy(), ev.pos_mi[m].to_numpy(), "right") - 1
            inside = (k >= 0) & (ev.pos_mi[m].to_numpy() <= sd.hi.to_numpy()[np.clip(k, 0, len(sd) - 1)])
            ev.loc[m, "tmc"] = np.where(inside, sd.id.to_numpy()[np.clip(k, 0, len(sd) - 1)], None)
        et = ev.dropna(subset=["tmc"]).groupby(["trip_uid", "tmc"], as_index=False)[["d_stop", "d_sig", "d_mid"]].sum()
        pairs = pairs.merge(et, on=["trip_uid", "tmc"], how="left").fillna({"d_stop": 0, "d_sig": 0, "d_mid": 0})
        pairs = pairs.merge(seg_df[["id", "ff"]].rename(columns={"id": "tmc", "ff": "inrix_ff_s"}), on="tmc")
        tmc = with_keys(pairs).groupby(["route", "wk", "hour", "tmc"]).agg(
            n=("bus_s", "size"), bus_s=("bus_s", "sum"), inrix_s=("inrix_s", "sum"), inrix_ff_s=("inrix_ff_s", "sum"),
            d_stop=("d_stop", "sum"), d_sig=("d_sig", "sum"), d_mid=("d_mid", "sum")).reset_index()
        tmc.to_parquet(PROC / "delay_tmc.parquet", index=False)
        tmc_ids = seg_df.id.tolist()
        a = tmc[["bus_s", "inrix_s", "inrix_ff_s", "d_stop", "d_sig", "d_mid"]].sum()
        log(f"INRIX segments (same 15-min slot, {int(tmc.n.sum()):,} traversals): bus {a.bus_s / 3600:,.0f} h vs traffic {a.inrix_s / 3600:,.0f} h "
            f"(ratio {a.bus_s / a.inrix_s:.2f}); gap {(a.bus_s - a.inrix_s) / 3600:,.0f} h, bus stops {a.d_stop / 3600:,.0f} h; "
            f"bus signal + between delay {(a.d_sig + a.d_mid) / 3600:,.0f} h vs traffic delay {(a.inrix_s - a.inrix_ff_s) / 3600:,.0f} h")
    elif (PROC / "delay_tmc.parquet").exists():
        (PROC / "delay_tmc.parquet").unlink()

    # ---- meta for the dashboard: parameters, unimpeded speeds, features
    # timepoint pseudo-stops carry a code (GORDCORN); show the nearest named stop with the code in brackets
    real = locs[locs.stop_desc.str.contains(" ", na=False)]

    def nice(loc_id):
        d = str(locs.stop_desc[loc_id])
        if " " in d or real.empty:
            return d
        near = (real.pos_mi - locs.pos_mi[loc_id]).abs()
        return f"{real.stop_desc[near.idxmin()]} ({d})" if near.min() <= 0.15 else d

    locs["stop_desc"] = [nice(i) for i in locs.index]
    dir_of_trip = runs.set_index("trip_uid").dir
    cs["dir"] = cs.trip_uid.map(dir_of_trip)
    stop_list = (cs.groupby(["to_loc", "dir"]).size().rename("visits").reset_index()
                 .assign(pos=lambda x: x.to_loc.map(locs.pos_mi), lat=lambda x: x.to_loc.map(locs.lat), lon=lambda x: x.to_loc.map(locs.lon),
                         desc=lambda x: x.to_loc.map(locs.stop_desc)))
    meta = {
        "bin_mi": DELAY_BIN_MI, "nbins": nbins,
        "params": {"ff_pct": DELAY_FF_PCT, "ff_window_mi": DELAY_FF_WINDOW_MI, "slow_mph": DELAY_SLOW_MPH, "stop_zone_ft": round(STOP_ZONE_MI * 5280),
                   "stop_loss_s": STOP_LOSS_S, "signal_up_ft": round(SIGNAL_UP_MI * 5280), "signal_down_ft": round(SIGNAL_DOWN_MI * 5280),
                   "dwell_cap_s": DWELL_CAP_S, "max_gap_s": MAX_GAP_S},
        "runs": int(n_runs),
        "vff": {d: [round(float(x), 1) for x in ff[d]] for d in DIRS},
        "signals": [{"id": int(s["sig_id"]), "pos": s["pos_mi"], "lat": s["lat"], "lon": s["lon"], "name": s["name"], "dirs": s["dirs"]} for s in sig],
        "stops": [{"id": int(x.to_loc), "dir": x.dir, "pos": round(float(x.pos), 3), "lat": round(float(x.lat), 5), "lon": round(float(x.lon), 5),
                   "name": str(x.desc), "visits": int(x.visits)} for x in stop_list.itertuples(index=False)],
        "tmc_ids": tmc_ids,
    }
    (PROC / "delay_meta.json").write_text(json.dumps(meta), encoding="utf-8")

    # ---- reports: weekday hotspots and a summary by direction and period
    signame = {s["sig_id"]: s["name"] for s in sig}
    wk_s = sigs[sigs.wk == 1].groupby(["dir", "sig_id"])[["n", "n_delayed", "d_sig"]].sum().reset_index()
    wk_s = wk_s.assign(kind="signal", name=wk_s.sig_id.map(signame), pos_mi=wk_s.sig_id.map({s["sig_id"]: s["pos_mi"] for s in sig}),
                       s_per_run=wk_s.d_sig / wk_s.n, share_delayed=wk_s.n_delayed / wk_s.n)
    wk_t = stp[stp.wk == 1].groupby(["dir", "loc_id"])[["n", "n_dwell", "d_stop", "apc_dwell"]].sum().reset_index()
    wk_t = wk_t.assign(kind="stop", name=wk_t.loc_id.map(locs.stop_desc), pos_mi=wk_t.loc_id.map(locs.pos_mi),
                       s_per_run=wk_t.d_stop / wk_t.n, share_delayed=wk_t.n_dwell / wk_t.n)
    hot = pd.concat([wk_s[["kind", "dir", "name", "pos_mi", "n", "s_per_run", "share_delayed"]],
                     wk_t[["kind", "dir", "name", "pos_mi", "n", "s_per_run", "share_delayed"]]], ignore_index=True)
    hot = hot[hot.n >= 30].sort_values("s_per_run", ascending=False).round({"pos_mi": 2, "s_per_run": 1, "share_delayed": 3})
    hot.to_csv(REP / "delay_hotspots.csv", index=False)
    log("weekday hotspots (seconds lost per run passing):")
    log(hot.head(14).to_string(index=False))
    period = pd.cut(ev.hour, [0, 6, 9, 15, 19, 24], labels=["early", "am", "mid", "pm", "eve"], right=False)
    runs_n = meta_run.assign(period=pd.cut(meta_run.hour, [0, 6, 9, 15, 19, 24], labels=["early", "am", "mid", "pm", "eve"], right=False)) \
        .groupby(["wk", "dir", "period"], observed=True).size().rename("runs")
    summ = ev.assign(period=period).groupby(["wk", "dir", "period"], observed=True)[["d_stop", "d_sig", "d_mid"]].sum().join(runs_n)
    for c in ("d_stop", "d_sig", "d_mid"):
        summ[c.replace("d_", "min_") + "_per_run"] = (summ[c] / summ.runs / 60).round(2)
    summ = summ.drop(columns=["d_stop", "d_sig", "d_mid"]).reset_index()
    summ.to_csv(REP / "delay_summary.csv", index=False)
    log(summ[summ.wk == 1].to_string(index=False))
    log(f"bins {len(bins):,} rows | signals {len(sigs):,} | stops {len(stp):,} -> {PROC}  ({time.time() - t_start:.0f}s)")


if __name__ == "__main__":
    main()
