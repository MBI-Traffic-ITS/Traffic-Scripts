# Traffic-Scripts

Scripts for manipulating, cleaning, and summarizing traffic data.
Code is versioned here; data stays local and is ignored by git.

## Layout

```
Traffic-Scripts/
├── scripts/
│   ├── python/      # .py scripts and small modules
│   ├── sql/         # .sql queries
│   └── notebooks/   # .ipynb exploratory notebooks
├── html/            # .html pages, dashboards, report templates
├── data/            # local only, ignored by git (see data/README.md)
│   ├── raw/
│   ├── external/
│   └── processed/
├── outputs/         # generated figures and reports, ignored by git
│   ├── figures/
│   └── reports/
├── docs/            # notes, data dictionaries, method write-ups
├── requirements.txt
└── .gitignore
```

## Conventions

- Put new Python scripts in `scripts/python/`. Name them by what they do,
  e.g. `aggregate_hourly_volumes.py`.
- Scripts should read from `data/` and write to `data/processed/` or
  `outputs/`. Resolve paths relative to the repo root (see `scripts/python/paths.py`),
  not the current working directory.
- HTML files (Plotly/Folium exports, dashboards, templates) go in `html/`.
  Large generated HTML that is not meant to be versioned goes in `outputs/reports/`.
- Data files are never committed. Common data extensions (`.csv`, `.xlsx`,
  `.parquet`, shapefiles, etc.) are ignored everywhere in the repo.
  Use `git add -f` for a small test fixture if one is truly needed.

## Setup

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

## NJ Transit bus data (spring 2025)

Raw files live in `data/raw/NJ Transit Bus Data/Mar 2025/` (not committed).
Run in order from the repo root:

```powershell
python scripts/python/njt_ingest.py          # xlsx/csv -> data/processed/njt_mar2025/*.parquet
python scripts/python/njt_explore_apc.py     # boarding/alighting, travel times, charts
python scripts/python/njt_explore_avl.py     # GPS pings, speeds, maps, APC overlap
```

Findings and column notes: [docs/njt_mar2025_data_notes.md](docs/njt_mar2025_data_notes.md).
Charts go to `outputs/figures/njt_mar2025/`, summary CSVs to `outputs/reports/njt_mar2025/`.
