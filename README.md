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
