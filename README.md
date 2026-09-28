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
python scripts/python/njt_build_dashboard.py   # -> outputs/reports/njt_mar2025/njt_dashboard.html
```

The dashboard is a full-screen map (60%) with a scrollable chart column
(40%). The **Filters** button at the top left slides out a 20% drawer and
shrinks the map to 40%. Drag the divider between map and charts to change
the split (remembered per browser; double-click to reset). Two tabs: **Performance & ridership** (OTP, stop
performance, boardings / alightings by stop coloured by route, stop on-time
bars, on-time pie per clicked stop, AVL pings; a 'US-9 corridor stops only'
filter drops the New York / Jersey City / Philadelphia ends) and **US-9 corridor travel times**
(stop-to-stop segment map and table, corridor travel time by entry hour,
cumulative time along the timepoint chain, slowest segments), and **Run speed
profiles** (speed vs. mile along US-9 for individual runs of a route, NB and
SB, with stops marked and a direction-of-travel arrow; pick date, number of
runs, colouring; download runs and their pings). Every chart has a ? icon
explaining what it shows and how it is computed, and a CSV button that
downloads exactly the data plotted (including hover fields).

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

Outputs land in `outputs/figures/njt_mar2025/` (PNG charts) and
`outputs/reports/njt_mar2025/` (summary CSVs and the dashboard).

The dashboard is a single HTML file: open it in a browser. Filters (route,
direction, day type, period, stop colouring, map layers) are mirrored in the
URL hash so a view can be bookmarked, e.g.
`njt_dashboard.html#route=139&dir=Inbound&day=weekday&period=pm&pings=1`.
The download buttons export the currently filtered stops, trips, AVL ping grid
and load profile as CSV. It needs internet access for the map tiles and the
Leaflet / Plotly libraries.

Column definitions, data-quality flags, key numbers, and suggested next steps:
[docs/njt_mar2025_data_notes.md](docs/njt_mar2025_data_notes.md).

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
