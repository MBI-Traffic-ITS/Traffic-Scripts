"""Run the whole NJ Transit pipeline for one dataset, in order.

    python scripts/python/njt_pipeline.py --dataset sep2026
    python scripts/python/njt_pipeline.py --dataset mar2025 --from performance

Steps (each is a script in this folder, run as a subprocess with
NJT_DATASET set so njt_common picks the right folders):

    ingest -> explore_apc -> explore_avl -> performance -> corridor
           -> corridor_pings -> run_profiles -> inrix_prep -> inrix_bus_compare
           -> delay_causes -> build_dashboard

`njt_us9_road.py` (OSM roadway geometry) is shared by all datasets and is
only run with --road; `data/external/us9_road.geojson` is in git already.
The two INRIX steps (scripts inrix_prep.py / inrix_bus_compare.py, no njt_
prefix) are skipped when INRIX/Travel Times has no CSV export.
"""

import argparse
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
# njt_common resolves NJT_DATASET on import, so put --dataset into the environment first
if "--dataset" in sys.argv[:-1]:
    os.environ["NJT_DATASET"] = sys.argv[sys.argv.index("--dataset") + 1].lower()
elif "NJT_DATASET" in os.environ:
    os.environ["NJT_DATASET"] = os.environ["NJT_DATASET"].lower()
from njt_common import DATASET, DATASETS  # noqa: E402

STEPS = ["ingest", "explore_apc", "explore_avl", "performance", "corridor",
         "corridor_pings", "run_profiles", "inrix_prep", "inrix_bus_compare", "delay_causes", "build_dashboard"]
INRIX_STEPS = {"inrix_prep", "inrix_bus_compare"}
INRIX_SRC = HERE.parents[1] / "INRIX" / "Travel Times"
SIGNALS = HERE.parents[1] / "data" / "external" / "us9_signals.geojson"
OSM_RAW = HERE.parents[1] / "data" / "external" / "us9_osm_raw.json"   # fetched by njt_us9_road.py and reused by njt_us9_signals.py


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", default=DATASET, type=str.lower, choices=sorted(DATASETS))
    ap.add_argument("--from", dest="start", default="ingest", choices=STEPS, help="first step to run")
    ap.add_argument("--to", dest="stop", default="build_dashboard", choices=STEPS, help="last step to run")
    ap.add_argument("--road", action="store_true", help="rebuild us9_road.geojson from OSM first")
    args = ap.parse_args()

    env = dict(os.environ, NJT_DATASET=args.dataset, PYTHONUNBUFFERED="1")
    steps = STEPS[STEPS.index(args.start):STEPS.index(args.stop) + 1]
    if args.road:
        steps = ["us9_road"] + steps
    t_all = time.time()
    for step in steps:
        script = HERE / (f"{step}.py" if step in INRIX_STEPS else f"njt_{step}.py")
        if step in INRIX_STEPS and not any(INRIX_SRC.glob("*.csv")):
            print(f"\n===== {step} skipped: no INRIX export in {INRIX_SRC} =====", flush=True)
            continue
        if step == "delay_causes" and not SIGNALS.exists():   # signal locations are shared by all datasets, built once from OSM
            if not OSM_RAW.exists():                           # on a fresh clone the OSM cache is missing (git-ignored): fetch it via njt_us9_road.py
                print("\n===== us9_road  (njt_us9_road.py, bootstrap for signals) =====", flush=True)
                if subprocess.call([sys.executable, str(HERE / "njt_us9_road.py")], env=env) != 0:
                    raise SystemExit("us9_road failed")
            print("\n===== us9_signals  (njt_us9_signals.py) =====", flush=True)
            if subprocess.call([sys.executable, str(HERE / "njt_us9_signals.py")], env=env) != 0:
                raise SystemExit("us9_signals failed")
        print(f"\n===== {step}  ({script.name}, dataset {args.dataset}) =====", flush=True)
        t = time.time()
        rc = subprocess.call([sys.executable, str(script)], env=env)
        if rc != 0:
            raise SystemExit(f"{step} failed with exit code {rc}")
        print(f"----- {step} done in {time.time() - t:.0f}s", flush=True)
    print(f"\npipeline complete in {time.time() - t_all:.0f}s", flush=True)


if __name__ == "__main__":
    main()
