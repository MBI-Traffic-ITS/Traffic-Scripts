"""Repo-relative path helpers.

Import this from any script so paths work regardless of the working
directory the script is launched from:

    from paths import DATA_RAW, DATA_PROCESSED, OUTPUTS_FIGURES
"""

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

DATA = REPO_ROOT / "data"
DATA_RAW = DATA / "raw"
DATA_EXTERNAL = DATA / "external"
DATA_PROCESSED = DATA / "processed"

OUTPUTS = REPO_ROOT / "outputs"
OUTPUTS_FIGURES = OUTPUTS / "figures"
OUTPUTS_REPORTS = OUTPUTS / "reports"

HTML = REPO_ROOT / "html"
DOCS = REPO_ROOT / "docs"


def ensure_dirs() -> None:
    """Create the local data/output folders if they are missing."""
    for p in (DATA_RAW, DATA_EXTERNAL, DATA_PROCESSED, OUTPUTS_FIGURES, OUTPUTS_REPORTS):
        p.mkdir(parents=True, exist_ok=True)


if __name__ == "__main__":
    ensure_dirs()
    print(f"Repo root: {REPO_ROOT}")
