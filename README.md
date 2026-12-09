# Traffic-Scripts

Scripts for manipulating, cleaning, and summarizing traffic and transit data.
Code is versioned here; data and generated outputs stay local and are ignored by git.

## Layout

```
Traffic-Scripts/
├── scripts/
│   ├── python/      # .py scripts and small modules
│   ├── sql/         # .sql queries
│   └── notebooks/   # .ipynb exploratory notebooks
├── html/            # .html pages, dashboards, report templates
├── data/            # local only, ignored by git (see data/README.md)
│   ├── raw/         # source files as received, read-only
│   ├── external/    # reference data (GIS layers, lookups)
│   └── processed/   # parquet/CSV produced by scripts, safe to regenerate
├── outputs/         # generated figures and reports, ignored by git
│   ├── figures/
│   └── reports/
├── docs/            # dataset notes, data dictionaries, method write-ups
├── requirements.txt
└── .gitignore
```

## Setup

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

Run every script from the repo root, e.g. `python scripts/python/njt_ingest.py`.

## Scripts

| Script | Purpose |
|---|---|
| `scripts/python/paths.py` | Repo-relative path constants (`DATA_RAW`, `DATA_PROCESSED`, `OUTPUTS_FIGURES`, ...). Import this instead of hard-coding paths. |
| `scripts/python/viz_style.py` | Shared matplotlib palette and axis styling. All charts import it. |
| `scripts/python/njt_ingest.py` | Convert the NJ Transit raw Excel/CSV files to parquet. Run once per new data drop. |
| `scripts/python/njt_explore_apc.py` | Boarding/alighting analysis: trip travel times, dwell, load profiles, schedule deviation, charts. |
| `scripts/python/njt_explore_avl.py` | AVL GPS ping analysis: speeds, ping intervals, corridor speed maps, overlap with APC trips. |
| `scripts/python/njt_common.py` | Shared NJT definitions: on-time window, periods, midnight unwrapping, trip builder, OTP / stop-performance / load-profile metric functions. |
| `scripts/python/njt_performance.py` | On-time performance, schedule adherence along the route, stop performance, and per-route load profiles. Charts + CSVs. |
| `scripts/python/njt_us9_road.py` | Builds the real US-9 roadway (northbound / southbound carriageways) from OpenStreetMap into `data/external/us9_road.geojson` (committed; delete `us9_osm_raw.json` to refetch). |
| `scripts/python/njt_corridor_geo.py` | Corridor geometry: loads the roadway, snaps points to the nearer carriageway, positions everything on a reference chainage (miles along the NB line). Falls back to a coarse timepoint centreline if the road file is missing. |
| `scripts/python/njt_corridor.py` | US-9 corridor (Lakewood to Old Bridge): stop-to-stop segment times, corridor traversal times, cumulative timepoint profiles. Charts + CSVs. |
| `scripts/python/njt_corridor_pings.py` | Snaps AVL pings to the US-9 roadway (within 200 ft), derives direction from movement along the road, and summarises pings per stop-to-stop link and per 0.05 mi road bin. |
| `scripts/python/njt_run_profiles.py` | Joins each corridor trip to its bus's snapped AVL pings (vehicle id + trip time window) to produce per-run speed-vs-mile traces for the dashboard's run-profile tab. |
| `scripts/python/njt_us9_signals.py` | Signalised intersections on US-9 from OpenStreetMap, with mile position and cross-street name, into `data/external/us9_signals.geojson`. Shared by all datasets. |
| `scripts/python/njt_delay_causes.py` | Splits the time each run loses on US-9 into bus stops, signals and in between, from the AVL pings and the APC dwell. Method and results: [docs/njt_delay_causes.md](docs/njt_delay_causes.md). |
| `scripts/python/inrix_prep.py`, `inrix_bus_compare.py` | INRIX travel-time distributions per segment, and bus vs general traffic on the same segments. See [docs/inrix_tt_map.md](docs/inrix_tt_map.md). |
| `scripts/python/njt_pipeline.py` | Runs every step in order for one dataset: `python scripts/python/njt_pipeline.py --dataset sep2026`. |
| `scripts/python/njt_export_selection.py` | Takes a `selection.json` downloaded from the dashboard and writes per-trip segment times, per-route summaries, trip totals and **raw AVL pings** for that selection. |
| `scripts/python/njt_build_dashboard.py` | Injects metrics, corridor tables, per-trip segment times and an AVL ping grid into `html/njt_dashboard_template.html` and writes the self-contained dashboard. |

All outputs are in **US units** (miles, mph, feet). The AVL device reports
speed in km/h; it is converted once in `njt_explore_avl.py`.
| `html/njt_dashboard_template.html` | Data-free dashboard template (Leaflet map + Plotly charts, filters, CSV downloads). Committed; the filled copy is not. |

## Datasets

### NJ Transit bus APC + AVL, 31 Mar - 31 May 2025

Raw files (not committed) live in `data/raw/NJ Transit Bus Data/Mar 2025/`:

- `Boading and Alitghting Data.xlsx` - stop-level passenger counts with scheduled
  and actual times, 8 routes (mostly route 139 Lakewood - New York).
- `AVL_TSP_Study.csv` - 30-second GPS pings clipped to the US-9 corridor
  between Howell and Marlboro, for the transit signal priority study.

Pipeline, in order:

```powershell
python scripts/python/njt_ingest.py            # raw -> data/processed/njt_mar2025/{apc,avl}.parquet
python scripts/python/njt_explore_apc.py       # -> apc_trips.parquet, apc_segments.parquet, charts, CSVs
python scripts/python/njt_explore_avl.py       # -> avl_clean.parquet, charts, CSVs
python scripts/python/njt_performance.py       # -> perf_*.csv/png, perf_{trips,stops,load}.parquet
python scripts/python/njt_us9_road.py          # -> data/external/us9_road.geojson (needs internet once; already committed)
python scripts/python/njt_corridor.py          # -> corr_*.csv/png, corr_{locs,segments,seg_agg,trips,profile}.parquet
python scripts/python/njt_corridor_pings.py    # -> corr_pings.parquet, corr_link_pings.parquet/csv, corr_road_bins.parquet
python scripts/python/njt_run_profiles.py      # -> corr_runs.parquet, corr_run_pings.parquet, corr_runs.csv
python scripts/python/njt_us9_signals.py       # -> data/external/us9_signals.geojson (once, shared by all datasets)
python scripts/python/njt_delay_causes.py      # -> delay_{events,bins,signals,stops,tmc}.parquet, delay_hotspots.csv
python scripts/python/njt_build_dashboard.py   # -> html/njt_dashboard_<dataset>.html
```

The dashboard uses the MBI Mobility Platform theme (navy top bar, light and
dark colours following the browser). Route, direction, days, period and
hours sit in a bar under the top bar and apply to every tab. **Options**
opens a drawer with the map layers, the tab's own settings and the
downloads. The map takes the left half; drag the divider to change the
split (remembered per browser; double-click to reset). Each tab opens with
its main charts and keeps the rest under **More detail**. Seven tabs:

- **Delay diagnosis**: where and why buses lose time on US-9. Minutes lost
  per run at bus stops, at signals and in between, against the delay of cars
  on the same stretch; seconds lost per 0.1 mi; a ranked table of signals and
  stops with a finding for each; delay by hour.
- **Bus vs traffic**: INRIX general traffic against the bus on the same
  segments. A waterfall from the traffic time to the bus time, bus ping
  speeds against INRIX speeds along the corridor, the INRIX distribution of a
  clicked segment and the segment by hour heat map.
- **Corridor times**: stop-to-stop segment map and table, segment selection,
  corridor travel time by entry hour, cumulative time along the timepoints.
- **Dwell time**: how long buses sit at each stop, from the APC
  arrival-to-departure clock. Show-as toggle switches every chart below
  between **median**, **mean**, **std dev**, **p90**, and **seconds per
  passenger**; nine KPI tiles including the trip-weighted population mean
  and the total trip-minutes spent dwelling. By-stop chart with NB/SB
  split and numeric labels; per route × direction summary; by hour of day
  (mean bars grow ± std error bars; median mode keeps a p90 overlay);
  top dwell stops; stop dwell table. Terminals are excluded because
  arrival and departure share a clock in the APC feed. Methodology is
  below under **How dwell time is computed**.
- **Ridership**: who gets on and off. Map coloured by boardings /
  alightings / activity / net load change; by-stop bars drawn separately for
  Northbound and Southbound when Direction = Both, stacked by route, with the
  total passengers at each bar end; an **Average per stop by route and
  direction** chart that ranks every route × direction by passengers per stop
  per trip (so routes with different headways compare fairly); by hour of
  day; load profile along the dominant pattern (mean + p90); top boarding
  and alighting stops; a dwell-vs-activity scatter with a fitted slope.
- **Run profiles**: speed vs. mile along US-9 for individual runs of a
  route, northbound and southbound, with stops marked.
- **On-time performance**: timepoint on-time share and schedule deviation.
  Stop on-time bars, on-time pie per clicked stop, OTP by hour, daily OTP,
  trip travel time histogram, stop performance table. Boardings and
  alightings live on the Ridership tab. 'US-9 corridor stops only' (in
  Options) drops the New York / Jersey City / Philadelphia ends.

Every chart has a ? icon explaining what it shows and how it is computed,
and a CSV button that downloads exactly the data plotted (including hover
fields).

Note: the AVL timestamps are UTC; `njt_ingest.py` converts them to local time
so they line up with the APC clock.

**Segment selection** (corridor tab, modelled on BusExplorer): click segments
on the map, or switch to span mode and click two stops. The page computes,
client-side, travel time for trips covering the whole selection (median,
mean, quartiles, p90, by route and by entry hour), a per-route x link table,
and the AVL ping count and speed on the selected links. A **segment x hour
heat map** (median seconds, min/mi, mph, p90 or observations per link per
hour, rows ordered along the corridor) covers all links or just the
selection; hourly charts always show the full day with the chosen period
shaded. Downloads from the drawer and under the selection panel: per-trip segment times, per-route summary, trip totals, AVL ping
summary, and a `selection.json`. For the **raw pings** inside the selection
run:

```powershell
python scripts/python/njt_export_selection.py selection.json
```

which writes `outputs/reports/njt_mar2025/selections/selection_*.csv`.

Outputs land in `outputs/figures/njt_<dataset>/` (PNG charts),
`outputs/reports/njt_<dataset>/` (summary CSVs) and `html/` (the dashboard).

The dashboard is a single HTML file: open it in a browser. Filters (route,
direction, day type, period, stop colouring, map layers) are mirrored in the
URL hash so a view can be bookmarked, e.g.
`njt_dashboard_sep2026.html#tab=diag&route=139&dir=Inbound&day=weekday&period=pm`.
The download buttons export the currently filtered stops, trips, AVL ping grid
and load profile as CSV. It needs internet access for the map tiles and the
Leaflet / Plotly libraries.

Column definitions, data-quality flags, key numbers, and suggested next steps:
[docs/njt_mar2025_data_notes.md](docs/njt_mar2025_data_notes.md) and
[docs/njt_sep2026_data_notes.md](docs/njt_sep2026_data_notes.md). Delay
causes (stops / signals / between) are written up in
[docs/njt_delay_causes.md](docs/njt_delay_causes.md).

### How dwell time is computed

From the APC (Automatic Passenger Counter) feed. Every stop event carries
`arr_time` (doors open) and `dep_time` (doors close) on the bus's own clock,
converted to seconds since midnight and unwrapped past midnight by
`load_apc()` in `njt_common.py`.

1. **Raw formula** (`njt_common.load_apc`, line ~126):
   ```python
   apc["dwell_sec"] = apc["dep_time_sec"] - apc["arr_time_sec"]
   ```
2. **Validity filter** (`njt_common.stop_performance`):
   ```python
   dwell_ok = ~is_first & ~is_last & dwell_sec.between(0, 900)
   ```
   Trip first and last stops are dropped (the APC often records
   `arr_time == dep_time` or a pull-in / layover offset there). Values must
   be in [0, 900] s — negatives are clock errors, zeros are silent events,
   and the > 15 min tail is clipped as a scheduled-layover or logging error.
3. **Aggregate** per route × direction × stop (and per daytype / period /
   hour):
   ```python
   med_dwell_s   = ("dwell_use", "median")
   mean_dwell_s  = ("dwell_use", "mean")
   std_dwell_s   = ("dwell_use", "std")
   p90_dwell_s   = ("dwell_use", lambda s: s.quantile(.90))
   dwell_per_pax = median of (dwell_sec / activity)   # activity = boardings + alightings
   ```
4. In the dashboard, the Dwell tab additionally drops stops with
   `med_dwell_s == 0 || null` (treated as terminals that had no non-first /
   non-last trip-rows).

**Caveats.** APC clock, not GPS; it is door-open-to-door-close plus any
lingering before departure. About 4.5 % of Sep 2026 stop rows have missing
`arr_time` / `dep_time` and never contribute. The 900 s cap truncates true
layovers — Route 132 outbound's Strickland Rd P&R median sits at 672 s,
right at the edge; longer layovers become missing at that trip instance,
not clipped to 900. `dwell_per_pax` is the median of per-row
`dwell_sec / activity` (where activity > 0), not a least-squares fit —
it approximates but does not equal the per-passenger slope a dwell-time
regression would produce.

### Sharing a dashboard

The default build embeds every data source available at build time,
including the licensed INRIX comparison. The embedded INRIX `source` path
also leaks your local filesystem location. A `--shareable` flag writes a
sanitised page you can commit and publish:

```powershell
python scripts/python/njt_build_dashboard.py --shareable  # html/njt_dashboard_<dataset>_shareable.html
```

The shareable build keeps the full INRIX comparison but replaces
`inrix.meta.source` with a short attribution string so the embedded page
carries no local filesystem paths. `.gitignore` keeps the full `*.html`
build out of git but lets `*_shareable.html` in. A `.github/workflows/`
Action publishes them through GitHub Pages on every push to `main`.

**Only publish if your INRIX / NJ TRANSIT data-use agreement permits
redistribution.** The shareable INRIX payload is 13.8 MB of per-segment
15-minute percentile travel times plus per-run bus-vs-INRIX pairings —
derived values, not raw readings, but still covered by most INRIX licences.

## Conventions

- New Python scripts go in `scripts/python/`, named by what they do
  (e.g. `aggregate_hourly_volumes.py`). Prefix scripts with a dataset tag
  when they are dataset-specific (`njt_`).
- Read from `data/raw/` or `data/external/`; write to `data/processed/` or
  `outputs/`. Never modify files in `data/raw/`.
- Prefer parquet for intermediate tables; it loads in seconds where the raw
  Excel takes minutes.
- Charts use `viz_style.py`: fixed categorical palette, one y-axis per chart,
  legend whenever there are two or more series.
- HTML files meant to be versioned (dashboards, templates) go in `html/`.
  Generated HTML reports go in `outputs/reports/`.
- Data files are never committed. Common data extensions (`.csv`, `.xlsx`,
  `.parquet`, shapefiles, archives) are ignored everywhere in the repo.
  Use `git add -f` only for a tiny test fixture.
