"""Synthetic INRIX-style sample data so the travel-time map runs without the
licensed files.

Writes, in the same layout and column names as an INRIX TMC export:
    data/raw/inrix_sample/Travel-Times-Sample.csv
    data/raw/inrix_sample/TMC_Identification.csv

Then build the map from it:
    python scripts/python/inrix_prep.py --sample

The sample has 24 TMC segments on a made-up two-way arterial, 30 days of
15-minute readings with an AM / PM peak that is stronger on weekdays, and
gaps on random bins so the loader's missing-data handling is exercised.
"""

import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from paths import DATA_RAW  # noqa: E402

OUT = DATA_RAW / "inrix_sample"
OUT.mkdir(parents=True, exist_ok=True)
rng = np.random.default_rng(9)

N_SEG = 12                       # per direction
DAYS = 30
LAT0, LON0 = 40.30, -74.30       # near the US-9 corridor, so the Esri basemap shows something familiar
CROSS = ["Main St", "Oak Ave", "Mill Rd", "Park Dr", "River Rd", "Church St", "Hill Rd", "Lake Ave", "School St", "Grove Rd", "Bridge St", "High St"]

# ---- segments: a gently curving line, split into 12 pieces, both directions
t = np.linspace(0, 1, N_SEG + 1)
lat = LAT0 + 0.11 * t
lon = LON0 + 0.02 * np.sin(t * np.pi * 1.3)
rows = []
for d, sign, code in (("NORTHBOUND", 1, "N"), ("SOUTHBOUND", -1, "-")):
    for i in range(N_SEG):
        a, b = (i, i + 1) if sign == 1 else (N_SEG - i, N_SEG - i - 1)
        mi = float(np.hypot((lat[b] - lat[a]) * 69.0, (lon[b] - lon[a]) * 52.9))
        rows.append(dict(tmc=f"999{code}{10000 + i}", road="Sample Pike", direction=d, intersection=CROSS[i if sign == 1 else N_SEG - 1 - i],
                         state="NJ", county="SAMPLE", zip="00000", start_latitude=round(lat[a], 6), start_longitude=round(lon[a], 6),
                         end_latitude=round(lat[b], 6), end_longitude=round(lon[b], 6), miles=round(mi, 6), road_order=float(i + 1),
                         timezone_name="America/New_York", type="P1.11", country="USA", active_start_date="2026-01-01 00:00:00-05:00", active_end_date="null"))
meta = pd.DataFrame(rows)
meta.to_csv(OUT / "TMC_Identification.csv", index=False)

# ---- readings: per segment free-flow 50 mph, peaks by direction
ts = pd.date_range("2026-09-01", periods=DAYS * 96, freq="15min")
hour = ts.hour + ts.minute / 60
weekday = (ts.dayofweek < 5).astype(float)
am = np.exp(-((hour - 7.75) / 1.1) ** 2)
pm = np.exp(-((hour - 17.0) / 1.4) ** 2)
out = []
for r in meta.itertuples(index=False):
    ff_mph = 50 + rng.normal(0, 3)
    peak = (am * 1.0 + pm * 0.5) if r.direction == "NORTHBOUND" else (am * 0.4 + pm * 1.1)
    factor = 1 + peak * (0.9 * weekday + 0.25) * rng.uniform(0.7, 1.5)   # travel-time multiplier
    noise = np.exp(rng.normal(0, 0.12 + 0.18 * peak, len(ts)))
    tt_min = r.miles / ff_mph * 60 * factor * noise
    spd = r.miles / (tt_min / 60)
    keep = rng.random(len(ts)) > 0.08                                     # random gaps
    df = pd.DataFrame({"tmc_code": r.tmc, "measurement_tstamp": ts.strftime("%Y-%m-%d %H:%M:%S"), "speed": spd.round(2),
                       "historical_average_speed": round(ff_mph * 0.85, 2), "reference_speed": round(ff_mph, 2),
                       "travel_time_minutes": tt_min.round(2), "confidence_score": 30.0,
                       "cvalue": rng.uniform(60, 100, len(ts)).round(2)})
    out.append(df[keep])
tt = pd.concat(out, ignore_index=True)
tt.to_csv(OUT / "Travel-Times-Sample.csv", index=False)
print(f"sample: {len(meta)} segments, {len(tt):,} readings -> {OUT}")
