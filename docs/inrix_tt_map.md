# INRIX travel times: map, dashboard tab and bus comparison

INRIX travel-time distributions per road segment, in two places:

- **Dashboard tab "Bus vs traffic"** in `html/njt_dashboard_<dataset>.html`
  (built by `njt_build_dashboard.py`): the INRIX segments on the corridor map with
  the dashboard's filters (route, direction, day type, period, hour range) plus
  day of week and date window; editable class limits in the map legend, shared
  colour schemes, click-to-zoom from every chart, CSV download on every chart and
  table; and the **bus vs general traffic** comparison described below.
- **Stand-alone page** `html/inrix_tt_map.html` (MapLibre + D3, from
  `html/inrix_tt_map_template.html`): hover a segment for its time-of-day
  travel-time bands, click to pin, slider / play through the day. Dates, day of
  week and direction selects.

No install is needed. Both pages are self-contained HTML files that load their
libraries from a CDN and carry their data embedded. Python with pandas does the
preprocessing.

## Files

| File | Role |
|---|---|
| `scripts/python/inrix_prep.py` | reads the INRIX CSVs, computes per-segment distributions per date window and day type, builds the segment geometry, writes `data/processed/inrix/{segments.geojson, distributions.json, readings.parquet}` and the stand-alone page. |
| `scripts/python/inrix_bus_compare.py` | bus travel time over each INRIX segment from the AVL run match, paired with the INRIX reading of the same 15-minute slot. Writes `data/processed/<dataset>/inrix_bus_{pairs,agg,runs}.parquet` and CSVs under `outputs/reports/<dataset>/`. |
| `scripts/python/njt_build_dashboard.py` | embeds both outputs (when present) as the INRIX tab of the dashboard. |
| `html/inrix_tt_map_template.html` | stand-alone page, data-free, versioned. |
| `scripts/python/inrix_make_sample.py` | synthetic sample data so the map runs without licensed files. |

Pipeline order: `njt_run_profiles.py` → `inrix_prep.py` → `inrix_bus_compare.py`
→ `njt_delay_causes.py` → `njt_build_dashboard.py` (`njt_pipeline.py` runs them in this order and skips
the INRIX steps when there is no export).

## Where the INRIX data goes

INRIX data is licensed. **Do not commit it.** Put the export in
`INRIX/Travel Times/` at the repo root (the folder is git-ignored):

- the readings CSV (any name): INRIX TMC columns `tmc_code, measurement_tstamp,
  speed, historical_average_speed, reference_speed, travel_time_minutes,
  confidence_score, cvalue`, or the XD columns `xd_id, timestamp,
  travel_time_sec, speed_mph, confidence`;
- `TMC_Identification.csv` with start / end coordinates, road, direction,
  intersection, miles and road_order; or a `segments.geojson` with
  `xd_id, road_name, direction, length_mi` properties, which is used as-is.

Another folder works with `--src path`.

## Build and open

```
python scripts/python/inrix_prep.py              # licensed data in INRIX/Travel Times
python scripts/python/inrix_bus_compare.py       # needs corr_runs / corr_run_pings of the NJT dataset
python scripts/python/njt_build_dashboard.py     # dashboard with the INRIX tab
python scripts/python/inrix_prep.py --sample     # synthetic data (run inrix_make_sample.py first)
```

Open `html/njt_dashboard_<dataset>.html` or `html/inrix_tt_map.html` in a browser
(double-click; no server needed). Both keep their state in the URL hash, so a
link reproduces a view (including the selected segment).

## What is computed

**Distributions** (`inrix_prep.py`). Per date window, segment and day type
(all / weekday / weekend / Monday .. Sunday), for each of the 96 fifteen-minute
slots: sample count, p5, p25, p50, p75, p95 and mean travel time in seconds, and
mean speed. Free-flow is the 5th percentile of every reading of the segment in
the window; travel-time index = p50 / free-flow, planning-time index =
p95 / free-flow. INRIX's `reference_speed` is carried as a second reference.
Date windows: `all` (every date in the export) and `bus` (the dates of the NJT
dataset's corridor runs, so both sources cover the same days). When the
dashboard colours by a period or hour range, the value is the n-weighted mean of
the 15-minute values in that range.

**Segment geometry.** TMCs described in `TMC_Identification.csv` are sliced from
the carriageway of their direction in `data/external/us9_road.geojson` when both
endpoints snap within 0.15 mi (straight lines otherwise). The US-9 export
describes the **southbound** TMCs only, although the readings cover both
directions. Northbound TMCs are *derived*: INRIX computes travel time as
length / speed, so each TMC's length is implied by its readings (median of
speed × travel time; it reproduces the table's lengths to four decimals for the
southbound TMCs). Northbound pieces are chained in location order along the
northbound carriageway (`+X` = the roadway piece arriving at location X, `PX` =
the intersection piece at X) and the chain is rescaled between the intersection
positions the southbound table gives, so it cannot drift. They are flagged
`derived` in `segments.geojson`; the segment table shows the implied lengths.

**Bus vs general traffic** (`inrix_bus_compare.py`). For every matched bus run
(`njt_run_profiles.py`) and every INRIX segment in its direction, the time the
bus entered and left the segment is interpolated from its AVL pings (positions on
the corridor chainage; a ping gap of more than 120 s at a crossing, or pings that
stray from the segment, reject the traversal). That gives the bus travel time
over exactly the INRIX segment, including stop dwell inside it, and the stopped
time (pings at 2 mph or less). The INRIX reading of the 15-minute slot containing
the traversal's midpoint, on the same date, is the general-traffic travel time.
Outputs: one row per run × segment (`inrix_bus_pairs`), aggregates per segment ×
route (0 = all) × day type × period / hour (`inrix_bus_agg`: n, median / p25 /
p75 bus seconds, moving seconds, stopped share, INRIX median of the same slots,
median ratios), and one row per run summed over its segments (`inrix_bus_runs`).

The dashboard tab (**Bus vs traffic**) opens with two comparisons built from
`njt_delay_causes.py` (see `docs/njt_delay_causes.md`): a waterfall from the
INRIX time to the bus time over the same segments and slots (bus stops, signal
and queue delay beyond the cars' delay, lower cruising speed), and bus ping
speeds in a 0.3 mi moving window against the INRIX speed per segment, with
signals and stops marked. Below them: INRIX or bus metrics on the map and the
segment × hour heat map, and the selected segment's INRIX distribution by slot
with the bus medians by hour on top. Under **More detail**: speeds per INRIX
segment (INRIX, bus incl. stops, bus moving); corridor-wide speeds and bus /
traffic ratio by hour; the per-run ratio histogram; a segment-hour scatter
against the 1:1 line; and the segment table.

## Notes on the US-9 export (Sep 2025 – Nov 2026)

81 TMCs (40 southbound in the table, 41 northbound derived), County Line Rd to
Ticetown Rd, every 15 minutes with no gaps. The bus comparison covers Sep 2026
(4,590 runs, about 123,000 run × segment traversals; the AVL extract spans
roughly mile 4 to 22 of the corridor). Intersection TMCs are a few hundred feet
long, so their bus times come from interpolation over one or two pings and are
noisier than the roadway pieces.
