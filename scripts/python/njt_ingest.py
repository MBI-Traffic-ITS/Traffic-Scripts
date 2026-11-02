"""Convert the NJ Transit raw APC / AVL files of one dataset to parquet.

The dataset is chosen with the NJT_DATASET environment variable (see
njt_common.DATASETS). Two raw layouts are handled:

  APC  - Excel (Mar 2025) or CSV (Sep 2026). Same columns; the CSV adds
         garage_id / garage_name, which are kept when present. Times are
         clock strings ("HH:MM" or "HH:MM:SS") or datetime.time objects.
  AVL  - CSV with HEADERTIME, VEHICLEID, LATITUDE, LONGITUDE, DEVIATION,
         HEADING, SPEED, ONROUTE. The Mar 2025 extract also has
         MESSAGEHEADERID / MESSAGETYPE; when missing, msg_id is the row
         number and msg_type is 1 (periodic location) so downstream code
         sees the same schema.

Outputs (data/processed/<dataset folder>/):
    avl.parquet
    apc.parquet

Run once per dataset; the parquet files load in seconds afterwards.
"""

import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from njt_common import DATASET, DS, PROC, RAW_DIR  # noqa: E402

OUT_DIR = PROC

APC_COLS = {
    "Date": "service_date",
    "garage_id": "garage_id",
    "garage_name": "garage_name",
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
    """datetime.time / 'HH:MM[:SS]' string / NaN -> seconds since midnight."""
    def conv(t):
        if t is None or t != t:
            return float("nan")
        if isinstance(t, pd.Timestamp):
            t = t.time()
        if isinstance(t, str):
            parts = t.strip().split(":")
            try:
                h, m = int(parts[0]), int(parts[1])
                sec = int(float(parts[2])) if len(parts) > 2 and parts[2] else 0
            except (ValueError, IndexError):
                return float("nan")
            return h * 3600 + m * 60 + sec
        return t.hour * 3600 + t.minute * 60 + t.second
    return s.map(conv).astype("float64")


def ingest_apc() -> None:
    t = time.time()
    src = RAW_DIR / DS["apc"]
    if src.suffix.lower() in (".xlsx", ".xls"):
        df = pd.read_excel(src, engine="openpyxl")
    else:
        df = pd.read_csv(src, dtype=str)
    print(f"APC read: {len(df):,} rows from {src.name} in {time.time()-t:.0f}s", flush=True)
    df = df.rename(columns=APC_COLS)
    df["service_date"] = pd.to_datetime(df["service_date"])
    for c in ("trip_start", "trip_end", "sched_time", "arr_time", "dep_time"):
        df[c + "_sec"] = _time_to_seconds(df[c])
        df = df.drop(columns=c)
    int_cols = ["bus", "trip_key", "route", "run", "pattern", "stop_id", "stop_seq", "boardings", "alightings"]
    if "garage_id" in df:
        int_cols.append("garage_id")
    for c in int_cols:
        df[c] = pd.to_numeric(df[c], errors="coerce").astype("Int64")
    for c in ("lat", "lon"):
        df[c] = pd.to_numeric(df[c], errors="coerce").astype("float64")
    str_cols = ["block", "route_name", "direction", "stop_desc"]
    if "garage_name" in df:
        str_cols.append("garage_name")
    for c in str_cols:
        df[c] = df[c].astype("string")
    df.to_parquet(OUT_DIR / "apc.parquet", index=False)
    print(f"APC written -> {OUT_DIR/'apc.parquet'} ({time.time()-t:.0f}s)", flush=True)


def ingest_avl() -> None:
    t = time.time()
    src = RAW_DIR / DS["avl"]
    df = pd.read_csv(
        src,
        dtype={
            "MESSAGEHEADERID": "int64", "MESSAGETYPE": "int8", "VEHICLEID": "string",
            "LATITUDE": "float64", "LONGITUDE": "float64", "DEVIATION": "int32",
            "HEADING": "int16", "SPEED": "int16", "ONROUTE": "int8",
        },
        parse_dates=["HEADERTIME"],
    )
    print(f"AVL read: {len(df):,} rows from {src.name} in {time.time()-t:.0f}s", flush=True)
    df.columns = [c.lower() for c in df.columns]
    df = df.rename(columns={"messageheaderid": "msg_id", "headertime": "ts",
                            "messagetype": "msg_type", "vehicleid": "vehicle",
                            "latitude": "lat", "longitude": "lon"})
    if "msg_id" not in df:
        df["msg_id"] = np.arange(len(df), dtype="int64")
    if "msg_type" not in df:
        df["msg_type"] = np.int8(1)
    n_bad = int((~df["vehicle"].str.fullmatch(r"\d+")).fillna(True).sum())
    if n_bad:
        print(f"AVL: {n_bad} rows with a non-numeric vehicle id set to NA", flush=True)
    df["vehicle"] = pd.to_numeric(df["vehicle"], errors="coerce").astype("Int64")
    # HEADERTIME is UTC (verified on both extracts: APC trip windows match the
    # pings only with a +4 h shift, and the quietest ping hours are 05-07 UTC
    # = 1-3 AM local). Convert to local New York time so it lines up with the
    # APC clock.
    df["ts_utc"] = df["ts"]
    df["ts"] = df["ts"].dt.tz_localize("UTC").dt.tz_convert("America/New_York").dt.tz_localize(None)
    df = df.sort_values(["vehicle", "ts", "msg_id"]).reset_index(drop=True)
    df = df[["msg_id", "ts", "ts_utc", "msg_type", "vehicle", "lat", "lon", "deviation", "heading", "speed", "onroute"]]
    df.to_parquet(OUT_DIR / "avl.parquet", index=False)
    print(f"AVL written -> {OUT_DIR/'avl.parquet'} ({time.time()-t:.0f}s)", flush=True)


if __name__ == "__main__":
    which = sys.argv[1] if len(sys.argv) > 1 else "both"
    print(f"dataset {DATASET}: {RAW_DIR} -> {OUT_DIR}", flush=True)
    if which in ("apc", "both"):
        ingest_apc()
    if which in ("avl", "both"):
        ingest_avl()
