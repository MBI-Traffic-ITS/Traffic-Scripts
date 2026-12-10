# NJ TRANSIT US-9 bus performance dashboard — handoff for an LLM

Compact, self-contained reference for another AI model. Paste as a system
or user message, or include as a retrieval chunk; another model should be
able to answer questions about the dashboard and reason about edge cases
without further context.

## What it is

A single self-contained HTML page (`html/njt_dashboard_<dataset>.html`,
20–33 MB, data embedded) that analyses NJ TRANSIT bus service on the
**US-9 corridor between Lakewood Bus Terminal and Old Bridge Park & Ride**
(~26 mi, northern New Jersey). Built by Michael Baker International for an
ongoing transit-signal-priority / bus-performance study. Backed by a public
GitHub-Pages site via `.github/workflows/static.yml`, which deploys the
whole repo on every push to `main`. Repo:
`github.com/MBI-Traffic-ITS/Traffic-Scripts`.

Two parallel extracts are built from the same code, selected by the env
var `NJT_DATASET`:

- `sep2026` — 1–30 Sep 2026 (default)
- `mar2025` — 31 Mar – 31 May 2025

The dashboard is CDN-only (Leaflet + Plotly from jsDelivr / cdnjs, Esri
basemap tiles). Opens with `file://` or GitHub Pages; needs internet for
the libs and tiles.

## Data sources

| Source | Origin | What it carries |
|---|---|---|
| APC | NJT Automatic Passenger Counter, stop-event rows | `arr_time`, `dep_time`, `boardings`, `alightings`, per trip × stop |
| AVL | NJT bus GPS pings (~30 s cadence) | lat / lon / speed (km/h → mph), bounded roughly to the US-9 box mile 4–22 |
| INRIX | Licensed per-TMC 15-minute travel-time readings | general-traffic baseline; **not redistributable** per most DOT agreements |
| OSM | Overpass API | US-9 carriageway geometry, 45 signalised intersections with cross-street names |

A `--shareable` build on `njt_build_dashboard.py` rewrites the
`inrix.meta.source` field (local filesystem path) to a short attribution
string, so published files carry no personal paths. The INRIX data itself
is included; redistribution still requires an agreement.

## Pipeline (scripts under `scripts/python/`, run from repo root)

1. `njt_ingest.py` — raw CSV / XLSX → `data/processed/njt_<key>/{apc,avl}.parquet`. Converts AVL UTC → `America/New_York`; drops exact-duplicate pings; converts speed km/h → mph.
2. `njt_explore_apc.py`, `njt_explore_avl.py` — descriptive tables + charts.
3. `njt_performance.py` → `perf_{trips,stops,load}.parquet` (on-time performance + load profiles).
4. `njt_corridor.py` → `corr_{locs,segments,trips,profile,seg_agg}.parquet` (stop-to-stop times along US-9).
5. `njt_corridor_pings.py` → snaps AVL pings to the carriageway, `corr_pings.parquet`.
6. `njt_run_profiles.py` → per-run speed traces (APC trip × AVL pings).
7. `inrix_prep.py` + `inrix_bus_compare.py` — INRIX distributions + bus-vs-INRIX per segment.
8. `njt_us9_signals.py` → `data/external/us9_signals.geojson` (OSM signals, one-off, shared across datasets).
9. `njt_delay_causes.py` → splits each run's lost time into bus stops / signals / between, against the bus's own unimpeded speed.
10. `njt_build_dashboard.py` → injects all payloads as one `const DATA = {...}` into `html/njt_dashboard_template.html` (templated with `/*__DATA__*/null` placeholder) → `html/njt_dashboard_<dataset>.html`. `--shareable` writes `_shareable.html`.

All steps run in order via
`python scripts/python/njt_pipeline.py --dataset sep2026`.

## Dashboard structure

Shared chrome:

- Topbar: tabs + MBI branding + dataset / date-range badge.
- Filterbar (applies to every tab): **Route · Direction · Days · Period · Hours**.
- Options drawer (per-tab map layers, scoped controls, CSV downloads).
- Map on the left, scrollable chart column on the right. Divider is draggable, state in `localStorage`.
- URL hash carries all state (tab, filters, selected stop, segment, metric, colour scheme, class breaks) so a view is bookmarkable. Example: `#tab=dwell&dwm=mean&route=139&dir=Inbound&day=weekday&period=pm`.
- Light + dark modes follow the OS; the `C` palette is rebuilt via `matchMedia('(prefers-color-scheme: dark)').addEventListener('change', …)`.

Seven tabs, in order:

1. **Delay diagnosis** (default). Where each run loses time: stops / signals / between-the-two. Heroes show minutes per run per cause plus the cars' delay on the same stretch (INRIX median − free-flow). Ranked worst-location table with per-row finding (`Cars delayed too` vs `Bus delayed more than cars`). Map coloured by largest cause per 0.1 mi.
2. **Bus vs traffic** (INRIX). Waterfall from INRIX time → bus time (bus stops + signals / queues beyond cars + lower cruising speed). 0.3 mi moving-window bus speed vs INRIX per TMC. Segment × hour heat map, per-run ratio histogram, 1:1 scatter, selected-segment distribution.
3. **Corridor times**. Stop-to-stop segment map + selection (click links or two stops), corridor travel time by entry hour, cumulative time along timepoints, slowest segments.
4. **Ridership**. Map coloured by boardings / alightings / activity / net load change. By-stop chart NB + SB side-by-side when `Direction = Both`, numeric labels at bar ends. Route × direction summary. Hourly grouped bars. Load profile mean + p90. Show-as bar: Totals / Avg per trip / Avg per hour / Avg per hour per bus.
5. **Dwell time**. Same stop payload, five metrics (**Show-as** bar): `median` / `mean` / `std dev` / `p90` / `seconds per passenger`. NB/SB by-stop chart, route × direction, hourly (mean has ± std error bars, median has p90 overlay), top dwell stops, table. Terminals excluded via `dwellIsTerminal = med_dwell_s == 0 || null`.
6. **Run profiles**. Per-matched-run speed vs. mile for a chosen route, both directions, with stops marked.
7. **On-time performance**. Timepoint OTP (window −1 / +5 min), stop OTP bars, OTP by hour, daily OTP, trip travel-time histogram, stop performance table.

## Key definitions another model needs to reason correctly

- **On-time window**: `[-1, +5]` minutes vs schedule at timepoints. Departure deviation at the first timepoint of a trip, arrival deviation elsewhere. Constants in `scripts/python/njt_common.py`: `EARLY_MIN=-1.0`, `LATE_MIN=5.0`, `SEATS=57`.
- **Periods**: `early` 00–06, `am` 06–09, `mid` 09–15, `pm` 15–19, `eve` 19–24.
- **Day types**: `all`, `weekday`, `weekend`, and (INRIX / delay-causes only) `mon`..`sun`.
- **Dwell**: `dwell_sec = dep_time_sec - arr_time_sec`, filtered to `~is_first & ~is_last & 0 ≤ dwell_sec ≤ 900`. Aggregated as median, mean, std, p90 per route × direction × stop × (daytype × period × hour). `dwell_per_pax` = median of per-row `dwell_sec / activity` where `activity > 0`.
- **Unimpeded bus speed** (delay-causes): 85th percentile of moving ping speeds within 0.2 mi of each 0.1 mi bin, clipped 15–60 mph. Delay = time taken − distance ÷ unimpeded speed, never negative. Attribution order: **stop** (within 210 ft of a served stop, up to `APC_dwell + 15 s` per visit), then **signal** (within 630 ft upstream to 160 ft downstream), then **between**.
- **Metrics** on the Ridership tab:
  - `total` = sum over window.
  - `per_trip` = total ÷ trips.
  - `per_hour` = total ÷ hours-in-window.
  - `per_hour_per_bus` = total ÷ hours ÷ unique buses (**fleet-wide** for by-stop, **per route × direction** for the route × direction chart).
- **INRIX indices**: `TTI = p50 / free_flow`, `PTI = p95 / free_flow`, where `free_flow` = 5th percentile of all readings.
- **Corridor chainage**: miles along the OSM northbound carriageway, 0 at Lakewood, ~26 at Old Bridge. SB positions are projected onto the same chainage.

## Data caveats (do not over-claim)

- APC times are the bus's internal doors clock, not GPS. ~4.5 % of Sep 2026 stop rows have missing arr/dep and never contribute to dwell.
- The 900 s dwell cap drops true layovers above 15 min as missing at that trip (not clipped to 900). Example: Route 132 Strickland Rd P&R median = 672 s, right at the edge.
- Sep 2026 trip volume is ~50 % higher than Mar 2025 — this is a **fleet / extract-coverage difference**, not ridership growth. Do not label it as growth without NJT confirmation.
- AVL `HEADERTIME` is UTC — always join APC and AVL only via the `America/New_York` `ts` column `njt_ingest.py` produces.
- AVL bounding box clips the corridor to roughly mile 4–22; runs have no pings near Lakewood or Old Bridge terminals.
- Mar 2025 extract has no INRIX bus-compare rows embedded (the pipeline step has not been run for that dataset), so its Bus-vs-traffic tab shows segments but no per-run comparisons.
- `inrix.meta.source` on the published shareable has been rewritten; the real path is on the author's local machine only.
- INRIX is licensed. The shareable publishes **derived aggregates** (15-minute percentile travel times per TMC + bus-INRIX pairings), not raw INRIX readings; redistribution still requires an agreement with NJ TRANSIT / INRIX.
- APC boardings and alightings are vendor-balanced per trip; per-stop shares are reliable, but individual-row balance is a post-processing artefact.
- Dwell per passenger (`dwell_per_pax`) is a median of per-row ratios, not a least-squares slope; useful as a dwell-model rule of thumb (~4 s / passenger) but not a formal regression coefficient.

## Where to find more

- `README.md` — full file layout, pipeline commands, methodology for dwell, sharing instructions.
- `CLAUDE.md` — tab names + JS entry points (for someone editing the template).
- `docs/njt_delay_causes.md` — delay-cause methodology in detail.
- `docs/inrix_tt_map.md` — INRIX processing.
- `docs/njt_sep2026_data_notes.md`, `docs/njt_mar2025_data_notes.md` — per-dataset column definitions, data-quality flags, headline numbers.

## Minimal recipes for an LLM answering questions about the dashboard

- **Reproduce a chart value**: filter `DATA.stops` (or `DATA.trips`, `DATA.corridor.seg_trip`, etc.) in the same way the tab does, then apply the stated aggregate (median / mean / std / sum). Payload field names are listed in each payload's `<name>_cols` array.
- **Share a bookmarked view**: copy the full URL including everything after `#`.
- **Export plotted data**: every chart has a ⬇ CSV button under its heading; every table has one in Options.
- **Rebuild from scratch**: `python scripts/python/njt_pipeline.py --dataset sep2026`. Add `--shareable` to the final `njt_build_dashboard.py` invocation for a publishable copy.
- **Map a human question to a tab**:
  - "Why is bus X slow?" → Delay diagnosis.
  - "Is traffic causing it?" → Bus vs traffic.
  - "How long is each segment?" → Corridor times.
  - "Who is riding?" → Ridership.
  - "How long are the stops?" → Dwell time.
  - "What does one bus look like?" → Run profiles.
  - "Is it running on schedule?" → On-time performance.

## Headline numbers (Sep 2026, weekday, all routes) to sanity-check against

- Trips: 3,758; Boardings: 140,147 (37.3 / trip).
- On-time at timepoints: 53 % (origin departures 80 %, destination arrivals 21 %).
- Delay per run over 17.7 mi: 13.9 min lost vs unimpeded 24.7 min — **39 % at bus stops, 45 % at signals, 16 % between**; cars lose 4.6 min on the same stretch.
- Dwell: 11 s median across stops, 37 s mean, 17 s std, 43 s p90, 3.9 s / passenger; total trip-minutes to dwell = 33,516.
- Peak boarding hour 06:00 (17,332 boardings total that hour); peak alighting hour 08:00 (14,678).
- Worst delay location: RT-9 at Union Hill Rd northbound, 67.6 s per run (99 % of 1,767 runs). Worst signal: Aldrich Rd northbound, 40 s per run (79 % of 804 runs).
- Worst median dwell: STRKLAND (Route 132 outbound), 672 s on 175 trips (activity 0.0 / trip — a scheduled layover, not passenger dwell).
