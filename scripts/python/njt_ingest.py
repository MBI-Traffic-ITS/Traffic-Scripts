"""Convert the NJ Transit March 2025 raw files to parquet.

Inputs  (data/raw/NJ Transit Bus Data/Mar 2025/):
    AVL_TSP_Study.csv                  - vehicle GPS pings
    Boading and Alitghting Data.xlsx   - stop-level APC records

Outputs (data/processed/njt_mar2025/):
    avl.parquet
    apc.parquet

Run once; the parquet files load in seconds afterwards.
"""

import sys
import time
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from paths import DATA_PROCESSED, DATA_RAW  # noqa: E402

RAW_DIR = DATA_RAW / "NJ Transit Bus Data" / "Mar 2025"
OUT_DIR = DATA_PROCESSED / "njt_mar2025"
OUT_DIR.mkdir(parents=True, exist_ok=True)

APC_COLS = {
    "Date": "service_date",
    "Bus": "bus",
    "trip_key": "trip_key",
    "Block": "block",
    "Trip Start Time": "trip_start",
    "Trip End Time": "trip_end",
    "Route_number": "route",
    "Run": "run",
    "Route Name": "route_name",
    "Direction": "direction",
    "Pattern": "pattern",
    "Stop Description": "stop_desc",
    "TAGeoID": "stop_id",
    "scheduled_time": "sched_time",
    "stoptime_arrival": "arr_time",
    "stoptime_depart": "dep_time",
    "Stop Sequence Number": "stop_seq",
    "Boardings": "boardings",
    "Alightings": "alightings",
    "Latitude": "lat",
    "Longitude": "lon",
}


def _time_to_seconds(s: pd.Series) -> pd.Series:
    """datetime.time / NaN -> seconds since midnight (float, NaN preserved)."""
    def conv(t):
        if t is None or t != t:
            return float("nan")
        if isinstance(t, pd.Timestamp):
            t = t.time()
        return t.hour * 3600 + t.minute * 60 + t.second
    return s.map(conv).astype("float64")


def ingest_apc() -> None:
    t = time.time()
    df = pd.read_excel(RAW_DIR / "Boading and Alitghting Data.xlsx", engine="openpyxl")
    print(f"APC read: {len(df):,} rows in {time.time()-t:.0f}s", flush=True)
    df = df.rename(columns=APC_COLS)
    df["service_date"] = pd.to_datetime(df["service_date"])
    for c in ("trip_start", "trip_end", "sched_time", "arr_time", "dep_time"):
        df[c + "_sec"] = _time_to_seconds(df[c])
        df = df.drop(columns=c)
    for c in ("bus", "trip_key", "route", "run", "pattern", "stop_id", "stop_seq",
              "boardings", "alightings"):
        df[c] = pd.to_numeric(df[c], errors="coerce").astype("Int64")
    for c in ("block", "route_name", "direction", "stop_desc"):
        df[c] = df[c].astype("string")
    df.to_parquet(OUT_DIR / "apc.parquet", index=False)
    print(f"APC written -> {OUT_DIR/'apc.parquet'} ({time.time()-t:.0f}s)", flush=True)


def ingest_avl() -> None:
    t = time.time()
    df = pd.read_csv(
        RAW_DIR / "AVL_TSP_Study.csv",
        dtype={
            "MESSAGEHEADERID": "int64", "MESSAGETYPE": "int8", "VEHICLEID": "string",
            "LATITUDE": "float64", "LONGITUDE": "float64", "DEVIATION": "int32",
            "HEADING": "int16", "SPEED": "int16", "ONROUTE": "int8",
        },
        parse_dates=["HEADERTIME"],
    )
    print(f"AVL read: {len(df):,} rows in {time.time()-t:.0f}s", flush=True)
    df.columns = [c.lower() for c in df.columns]
    df = df.rename(columns={"messageheaderid": "msg_id", "headertime": "ts",
                            "messagetype": "msg_type", "vehicleid": "vehicle",
                            "latitude": "lat", "longitude": "lon"})
    df["vehicle"] = pd.to_numeric(df["vehicle"], errors="coerce").astype("Int64")
    # HEADERTIME is UTC (verified: APC trip windows match the pings only with a
    # +4 h shift, and the quietest ping hours are 05-07 UTC = 1-3 AM local).
    # Convert to local New York time so it lines up with the APC clock.
    df["ts_utc"] = df["ts"]
    df["ts"] = df["ts"].dt.tz_localize("UTC").dt.tz_convert("America/New_York").dt.tz_localize(None)
    df = df.sort_values(["vehicle", "ts", "msg_id"]).reset_index(drop=True)
    df.to_parquet(OUT_DIR / "avl.parquet", index=False)
    print(f"AVL written -> {OUT_DIR/'avl.parquet'} ({time.time()-t:.0f}s)", flush=True)


if __name__ == "__main__":
    which = sys.argv[1] if len(sys.argv) > 1 else "both"
    if which in ("apc", "both"):
        ingest_apc()
    if which in ("avl", "both"):
        ingest_avl()
