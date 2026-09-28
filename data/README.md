# data/

Local data folder. **Nothing in here is committed** (see the root `.gitignore`).

| Folder | Purpose |
|---|---|
| `raw/` | Original source files exactly as received (counts, speeds, detector logs, GIS layers). Treat as read-only. |
| `external/` | Third-party reference data (shapefiles, lookup tables, station metadata). |
| `processed/` | Cleaned or aggregated files produced by scripts in `scripts/`. Safe to delete and regenerate. |

If a small sample file is needed for testing a script, add it with a
`git add -f` and keep it under a few hundred KB.
