# NJ Transit bus data, spring 2025: dataset notes for modeling

Source folder: `data/raw/NJ Transit Bus Data/Mar 2025/` (the folder name is
misleading; both files cover **31 Mar to 31 May 2025**).

Two files, two different views of the same fleet:

| File | What it is | Rows | Grain |
|---|---|---|---|
| `Boading and Alitghting Data.xlsx` | APC (automatic passenger counter) stop events | 566,166 | one row per trip x stop |
| `AVL_TSP_Study.csv` | AVL (automatic vehicle location) GPS pings | 5,451,505 raw, 5,220,544 after de-duplication | one row per vehicle ping, ~30 s apart |

Pipeline: `njt_ingest.py` (raw -> parquet), `njt_explore_apc.py`, `njt_explore_avl.py`.
Everything below is produced by those scripts; tables land in `outputs/reports/njt_mar2025/`
and figures in `outputs/figures/njt_mar2025/`.

## 1. APC data (boardings / alightings)

### Columns
`service_date, bus, trip_key, block, trip_start, trip_end, route, run, route_name,
direction, pattern, stop_desc, stop_id (TAGeoID), sched_time, arr_time, dep_time,
stop_seq, boardings, alightings, lat, lon`

- Times are clock times with no date. The scripts convert them to seconds since
  midnight and unwrap past-midnight trips within each trip.
- `sched_time` is populated only at **timepoints** (about 18% of stop rows).
  Every other stop has actual `arr_time` / `dep_time` but no schedule.
- `trip_key` repeats across days; use `service_date + trip_key` as the trip id
  (`trip_uid` in the processed tables).

### Coverage
- 61 service days, 8 routes, 8,590 trips, 246 buses, 522 stops, 67 patterns.
- Route 139 (Lakewood - Old Bridge - New York) is 56% of trips and 66% of boardings.
  Routes 67, 404, 64 follow. Routes 130, 132, 136, 63 are small.
- Route 404 (Cherry Hill - Philadelphia) is a South Jersey route and has no
  relationship to the TSP corridor. It is probably in the extract by accident.
- ~141 trips per day on weekdays; far fewer on weekends.
- Arrival/departure times are missing for 4% of stop rows. 99% of trips have a
  usable end-to-end travel time.

### Key numbers
| Metric | Value |
|---|---|
| Total boardings / alightings | 274,250 / 274,195 |
| Per-trip boarding minus alighting | mean 0.01, never more than 5 apart |
| Route 139 median observed vs scheduled end-to-end time | 95 vs 88 min |
| Route 67 | 170 vs 170 min |
| Route 64 | 144 vs 139 min |
| Arrival deviation at timepoints | median 2.5 min late; 34% > 5 min late; 17% early |
| Median stop-to-stop segment | 53 s, 0.63 km, 43 km/h implied |

### What the charts show
- **Ridership is a classic commuter shape** (`apc_hourly_profile.png`): weekday
  boardings peak 05:00-07:00 and 15:00-17:00, alightings lag by about an hour.
  Weekends are flat and roughly half the volume.
- **Route 139 inbound is where the delay lives** (`apc_travel_time_by_hour.png`):
  trips starting 14:00-17:00 run 115-130 min against a 95-105 min schedule.
  Outbound and early-morning trips run close to or under schedule.
  Route 404 outbound runs consistently under schedule.
- **Port Authority, Old Bridge Park/Ride and Lakewood terminal dominate**
  (`apc_top_stops.png`). On the corridor, RT-9 at Gordon's Corner, Union Hill
  Rd and Freehold Center are the main on-corridor stops.
- **Load profile for the busiest 139 inbound pattern** (`apc_load_profile_route139.png`):
  load builds to ~20 riders by mid-route and unloads almost entirely at Port Authority.
- **Dwell time grows roughly linearly with passenger activity**
  (`apc_dwell_vs_activity.png`): ~4 s per passenger up to ~15 passengers, then
  saturates. This is the relationship a dwell-time model needs.

### Data-quality flags
- Boardings and alightings balance almost perfectly per trip, so the counts
  have been **post-processed / balanced** by the vendor. Do not treat them as
  raw sensor counts; the balancing hides sensor error.
- 7% of trips have a negative running load at some stop, which is the residual
  of that balancing.
- The schedule-deviation histogram (`apc_schedule_deviation.png`) has an
  artificial spike at exactly **-15 min**. Treat that value as a sentinel.
- Terminal stops often record `arr_time == dep_time`, so dwell at terminals is 0
  and the 26+ activity bin in the dwell chart collapses. Exclude first/last
  stops when modeling dwell.
- Stops with the same coordinates appear as two records (a code like `OBRGPKRI`
  with a scheduled time, and the named stop with the actual times). Segment
  travel times between those pairs are 0 and are dropped.

## 2. AVL data (GPS pings)

### Columns
`msg_id, ts, msg_type, vehicle, lat, lon, deviation, heading, speed, onroute`

- **No route, trip, block or stop columns.** Linking pings to trips has to go
  through `vehicle` + `ts` against the APC trip windows.
- Pings are only reported inside a **bounding box** (lat 40.146-40.386,
  lon -74.320 to -74.208): the US-9 corridor from Howell to Marlboro plus the
  I-195 / Garden State Parkway diagonal. Vehicles vanish when they leave the box,
  which is why per-vehicle gaps can be days long. Treat gaps > 2 min as a new
  segment.
- `msg_type` 1 is 97% of rows (periodic location). Types 2-11 are event
  messages (door, stop, etc.); their meaning needs the vendor spec.
- **`speed` is km/h**, verified by regressing on GPS-derived speed
  (median ratio 1.06). Values > 130 are noise.
- **`deviation`** is minutes late (+) / early (-), saturated at +-63/64.
  69% of pings report exactly 0, so it is only populated on some vehicles or
  states. The APC timepoint deviation is a better lateness measure.
- 4% of raw rows are exact duplicates and are dropped.

### Key numbers
| Metric | Value |
|---|---|
| Vehicles | 436 |
| Weekday pings / distinct vehicles per day | ~100k / ~215 |
| Median ping interval | 30 s (99% within 2 min) |
| On-route share | 90% |
| Weekday median moving speed | 63 km/h at 06:00, 45-48 km/h from 11:00 to 21:00 |

### What the charts show
- **The corridor and its speed structure** (`avl_maps.png`): US-9 is the dense
  north-south spine at 30-50 km/h; the diagonal (I-195 / GSP) runs at 80+ km/h;
  the Freehold Center / Route 33 area around lat 40.25 is the slowest cluster.
- **AM vs PM** (`avl_speed_maps_peaks.png`): the PM peak has far more coverage
  and lower corridor speeds; AM inbound trips mostly use the highway diagonal.
- **Depot behaviour** (`avl_sample_vehicle_day.png`): vehicles sit at lat 40.197
  (the Howell garage) for hours with speed 0. Filter `speed > 3` and
  `onroute == 1` for any speed analysis.

## 3. Linking the two datasets

- 197 buses appear in both files. In the shared window, 6,714 of 8,590 APC
  trips (78%) belong to a bus that also has AVL pings (`avl_apc_overlap_by_route.csv`).
  Route 404's 3 "matched" buses are coincidental IDs, not real matches.
- Proposed join: for each APC trip, take pings with the same `vehicle` and
  `ts` between the trip's first departure and last arrival on that service
  date. Then snap pings to the trip's stop sequence (nearest stop within ~50 m)
  to get GPS-based arrival times and stop-to-stop trajectories at 30 s resolution.

## 4. Modeling-ready tables already produced

| File | Grain | Use |
|---|---|---|
| `data/processed/njt_mar2025/apc.parquet` | trip x stop | dwell, load, boarding models |
| `data/processed/njt_mar2025/apc_trips.parquet` | trip | end-to-end travel time, reliability |
| `data/processed/njt_mar2025/apc_segments.parquet` | consecutive stop pair | segment travel time / speed |
| `data/processed/njt_mar2025/avl_clean.parquet` | ping (+ gap, step distance, GPS speed) | trajectory, corridor speed |

## 5. Suggested next steps
1. Join AVL pings to APC trips (section 3) and compare GPS-derived stop
   arrivals with APC `arr_time` to quantify APC timestamp accuracy.
2. Define the TSP corridor as an ordered set of US-9 intersections and compute
   intersection-to-intersection travel times per trip from AVL.
3. Build a segment travel-time model with hour, direction, load, and stop
   activity as features, using `apc_segments.parquet`.
4. Ask the vendor for the `msg_type` code table and for the `deviation`
   population rule.
