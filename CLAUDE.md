# Traffic-Scripts

Python scripts for traffic data manipulation. Code is committed; data is not.

## Where things go
- `scripts/python/` — .py scripts. `scripts/sql/` — .sql. `scripts/notebooks/` — .ipynb.
- `html/` — .html files that should be versioned (dashboards, templates).
- `data/` — local input data, git-ignored. `raw/` is read-only source data,
  `processed/` is script output, `external/` is reference data.
- `outputs/` — generated figures/reports, git-ignored.
- `docs/` — notes and data dictionaries.

## Rules
- Never commit data files. `.gitignore` already blocks `data/` and common
  data extensions repo-wide; do not weaken it.
- Build file paths from `scripts/python/paths.py`, not from the CWD or
  hard-coded absolute paths.
- Scripts read from `data/raw` or `data/external` and write to
  `data/processed` or `outputs/`. Do not overwrite files in `data/raw`.
- Use pandas for tabular work; prefer parquet over CSV for intermediate files.

## Current dataset
- NJ Transit APC + AVL. Two extracts, selected with the `NJT_DATASET` env var
  (registry in `njt_common.DATASETS`): `sep2026` (1-30 Sep 2026, the default,
  notes in `docs/njt_sep2026_data_notes.md`) and `mar2025` (31 Mar - 31 May
  2025, notes in `docs/njt_mar2025_data_notes.md`). Each writes to its own
  `data/processed/njt_<key>`, `outputs/{figures,reports}/njt_<key>` folders;
  scripts import `PROC`, `FIG`, `REP` from `njt_common`, never build them.
- Pipeline: `njt_ingest.py` -> `njt_explore_apc.py` -> `njt_explore_avl.py`
  (or all steps: `python scripts/python/njt_pipeline.py --dataset sep2026`).
- The Sep 2026 AVL extract has no message id / type columns; `njt_ingest.py`
  fills them so downstream schema is identical. APC comes as CSV there and
  Excel for Mar 2025; the ingest handles both.
- Charts use `scripts/python/viz_style.py` (fixed palette, recessive axes). Keep to it.
- Performance metrics: `njt_performance.py`; dashboard: `njt_build_dashboard.py`
  fills `html/njt_dashboard_template.html` (keep the `/*__DATA__*/null` placeholder)
  and writes the finished page to `html/njt_dashboard_<dataset>.html` (~20 MB,
  data embedded, git-ignored; only the template is versioned).
- Shared definitions (OTP window, periods, `load_apc`, `build_trips`, metric
  functions) are in `njt_common.py`. Add new NJT metrics there, not in scripts.
- US-9 corridor analysis: `njt_corridor.py` (centreline hardcoded there; run
  before `njt_build_dashboard.py` so the corridor tab has data).
- Dashboard map basemaps are Esri tile services; OSM tiles block file:// pages.
- Units: everything user-facing is US (miles, mph, ft). The AVL device reports
  km/h; convert once in `njt_explore_avl.py` (`speed_mph`), never downstream.
- Corridor geometry lives in `njt_corridor_geo.py`; `njt_corridor_pings.py`
  needs `avl_clean.parquet` + corridor tables; `njt_export_selection.py`
  consumes the dashboard's selection.json.
- Roadway: `njt_us9_road.py` builds `data/external/us9_road.geojson` from OSM
  (force-added to git; small). All corridor positions are miles along its NB
  line. Rebuild order: us9_road -> corridor -> corridor_pings -> build_dashboard.
- AVL `HEADERTIME` is UTC; `njt_ingest.py` converts to America/New_York. Never
  join APC and AVL on raw AVL time. Run profiles: `njt_run_profiles.py` after
  `njt_corridor_pings.py`; dashboard tab 3 embeds all runs (~21 MB page).
- INRIX travel times: `inrix_prep.py` (reads `INRIX/Travel Times/`, licensed,
  git-ignored) writes `data/processed/inrix/` (dataset-independent) and fills
  `html/inrix_tt_map_template.html` -> `html/inrix_tt_map.html`; then
  `inrix_bus_compare.py` (bus vs INRIX per segment, needs the dataset's
  `corr_runs` / `corr_run_pings`) -> `njt_build_dashboard.py` embeds both as the
  dashboard's INRIX tab (page ~32 MB). `njt_pipeline.py` runs these two steps
  after `run_profiles` and skips them without an export. The export describes
  southbound TMCs only; northbound geometry is derived from lengths implied by
  the readings (see `docs/inrix_tt_map.md`). Day types there include mon..sun.
  `inrix_make_sample.py` + `inrix_prep.py --sample` for synthetic data.
  CDN-only, no Node.
- Delay causes (stops vs signals vs between): `njt_us9_signals.py` builds
  `data/external/us9_signals.geojson` from OSM once (shared by datasets);
  `njt_delay_causes.py` runs after `inrix_bus_compare.py` and before
  `njt_build_dashboard.py` and writes additive `delay_*.parquet` tables
  (seconds + run counts, so the page sums then divides). Zone sizes and
  thresholds are constants in `njt_common.py`. Method: `docs/njt_delay_causes.md`.
- Dashboard theme is the MBI Mobility Platform one (tokens copied from
  `MBI-Dashboard/web/styles.css` into the template's `:root`, light + dark).
  Read colours in JS through `C` (built from the tokens), never hard-code hex.
  Tabs: diag (default), inrix, corr, board ("Ridership"), dwell
  ("Dwell time"), runs, perf ("On-time performance"); secondary charts live
  in `<details class="more">`. dwell reads the same stop payload and uses a
  local `dwellMetric` variable (median / p90 / per_pax); terminals are
  filtered out via `dwellIsTerminal` because the APC feed sets dwell = 0 at
  trip endpoints. The by-hour chart aggregates HOUR_ROWS trip-weighted.
  The board tab reads the same stop payload as perf (per route /
  direction / daytype / period / hour) and uses `fBoardMetric`
  (total / per_trip / per_hour) for its figures and the map colour. When
  Direction = Both, the by-stop chart renders Northbound in cBoardBANB and
  Southbound in cBoardBASB (separate Plotly figures); otherwise cBoardBASB
  hides. drawBoardRoutes shows the route × direction summary (passengers per
  stop per trip) with numeric labels at the end of every bar.
