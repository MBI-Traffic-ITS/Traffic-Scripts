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
| Median stop-to-stop segment | 53 s, 0.39 mi, 27 mph implied |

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
- The arrival-deviation histogram (`apc_schedule_deviation.png`) has a spike
  at exactly **-15 min**. These are first-stop terminal *arrivals* 15 min
  before the scheduled *departure* (pull-in time), not a sentinel. Measure
  origin OTP on departure time; the performance script does this.
- Timepoints are recorded as **code-named pseudo-stops** (e.g. `OBRGPKRI`)
  at the same coordinates as the named stop (`OLD BRIDGE PARK/RIDE`). The
  pseudo-stop carries `sched_time`; the named stop carries ridership.
  `njt_common.attach_timepoints()` folds them together for stop-level tables.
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
- **`HEADERTIME` is UTC, not local time.** Joining APC trip windows to pings
  only works with a +4 h shift (99% of trips match, median 104 pings per
  run, vs 28% unshifted), and the quietest ping hours are 05-07 UTC = 1-3 AM
  local. `njt_ingest.py` converts to America/New_York (`ts`) and keeps the
  original as `ts_utc`. Every AVL hour-of-day figure is local time from
  that point on.
- `msg_type` 1 is 97% of rows (periodic location). Types 2-11 are event
  messages (door, stop, etc.); their meaning needs the vendor spec.
- **`speed` is reported in km/h** (verified by regressing on GPS-derived
  speed, median ratio 1.06) and converted to **mph** (`speed_mph`) in
  `njt_explore_avl.py`. Values above 80 mph are dropped as noise.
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
| Weekday median moving speed | 39 mph at 06:00, 28-30 mph from 11:00 to 21:00 |

### What the charts show
- **The corridor and its speed structure** (`avl_maps.png`): US-9 is the dense
  north-south spine at 20-30 mph; the diagonal (I-195 / GSP) runs at 50+ mph;
  the Freehold Center / Route 33 area around lat 40.25 is the slowest cluster.
- **AM vs PM** (`avl_speed_maps_peaks.png`): the PM peak has far more coverage
  and lower corridor speeds; AM inbound trips mostly use the highway diagonal.
- **Depot behaviour** (`avl_sample_vehicle_day.png`): vehicles sit at lat 40.197
  (the Howell garage) for hours with speed 0. Filter `speed_mph > 2` and
  `onroute == 1` for any speed analysis.

## 3. Linking the two datasets

- 197 buses appear in both files. In the shared window, 6,714 of 8,590 APC
  trips (78%) belong to a bus that also has AVL pings (`avl_apc_overlap_by_route.csv`).
  Route 404's 3 "matched" buses are coincidental IDs, not real matches.
- Proposed join: for each APC trip, take pings with the same `vehicle` and
  `ts` between the trip's first departure and last arrival on that service
  date. Then snap pings to the trip's stop sequence (nearest stop within ~50 m)
  to get GPS-based arrival times and stop-to-stop trajectories at 30 s resolution
  (`njt_corridor_pings.py` does the corridor-projection half of this).

## 4. Performance metrics (`njt_performance.py`)

Definitions live in `njt_common.py`: on-time = within **-1 / +5 min** of
schedule (departure at the first timepoint, arrival elsewhere); periods are
early (00-06), AM (06-09), midday (09-15), PM (15-19), evening (19-24);
seated capacity 57 for load factor.

| Output | Content |
|---|---|
| `perf_otp_by_route.csv`, `perf_otp_by_hour.csv`, `perf_otp_daily.csv` | early / on-time / late shares and deviation percentiles at timepoints |
| `perf_otp_trip_ends.csv` | origin departure OTP vs destination arrival OTP per trip group |
| `perf_adherence_by_timepoint.csv` | deviation progression along each route |
| `perf_running_time_by_period.csv` | observed / scheduled running-time ratio and its variability |
| `perf_stop_performance*.csv` | per stop: trips, boardings, alightings, served share, dwell median/p90, load leaving, OTP |
| `perf_load_profiles.csv`, `perf_max_load_points.csv` | mean / p90 load by stop sequence per route, direction, pattern, day type, period |

Headline results, all days:

| Route / direction | On-time at timepoints | Late share | Median dev (min) |
|---|---|---|---|
| 139 Inbound | 63% | 27% | 2.3 |
| 139 Outbound | 40% | 43% | 3.7 |
| 67 Inbound / Outbound | 47% / 38% | 34% / 46% | 2.4 / 4.2 |
| 64 Inbound / Outbound | 61% / 26% | 16% / 60% | 0.7 / 8.6 |
| 404 Inbound / Outbound | 69% / 54% | 19% / 28% | 2.3 / 2.2 |

- Origin departures are mostly on time (70-90%) but destination arrivals are
  not (13-30% for the corridor routes): lateness accumulates along the route.
- Outbound (from NYC) trips on 64, 132, 136 and 63 are late at the first
  timepoint after the Lincoln Tunnel and never recover. Route 64 outbound
  runs ~10 min late from Aldrich Rd onward.
- Route 64 inbound Jersey City timepoints (Grove St, Columbus/Hudson,
  Newport PATH) are ~45% *early*: the schedule there is padded.
- Dwell grows ~4 s per boarding+alighting up to ~15 passengers. Stops with
  median dwell over 3 min are terminals or layover points, not passenger
  effects.
- Weekday peak-point loads: route 139 inbound reaches ~47 (AM) and ~48
  (early morning) at Perrine Rd / Port Authority approach, i.e. 80-85% of
  seats on average and above capacity at p90. Outbound midday and PM peak
  loads at Old Bridge are ~45. No other route averages above 40.

## 4b. US-9 corridor travel times (`njt_corridor.py`, `njt_corridor_pings.py`)

All units are US: miles, mph, feet.

The corridor geometry is the real US-9 roadway from OpenStreetMap
(`njt_us9_road.py`): separate northbound and southbound carriageways,
chained south to north from just below Lakewood Bus Terminal to just above
Old Bridge Park & Ride (26.4 mi northbound line). Every position in the
corridor tables is a chainage in miles along the northbound line
("reference"). A coarse centreline through the route 139 timepoints remains
in `njt_corridor_geo.py` only to order OSM nodes and as a fallback.

Stops within 1.5 mi of the road count as corridor stops (182 locations, 25.9
mi span); this keeps the Freehold Center loop that the buses actually run and
drops the Englishtown / Tennent pattern variants. Stops within 300 ft of the
roadway are flagged `on_us9` (102 of 182); links between two such stops are
drawn along the road in the dashboard and get AVL ping summaries. Detour
links (Freehold Center loop, Lakewood terminal approach) are dashed and have
no ping summary. Timepoint pseudo-stops and named stops at the same
coordinates are merged into one location.

**AVL pings** are snapped to the nearer carriageway: 1.70 million pings fall
within 200 ft of US-9 (median offset 8 ft). Direction of travel is derived
from movement along the road (position change between the previous and next
ping of the same vehicle; the last known direction carries through stops),
which agrees with the raw heading field 98.6% of the time and with the
carriageway 95%. The remaining disagreements are the GPS noise that made
NB/SB hard to read before.

| Output | Content |
|---|---|
| `corr_locations.csv` | corridor stop locations with mile position along US-9 |
| `corr_segment_times.csv` | stop-to-stop times (dep -> next arr) per direction, day type, period; n, median, p25/p75/p90, miles, mph |
| `corr_trips.csv`, `corr_summary_by_period.csv` | each trip's corridor traversal: miles covered, observed minutes, scheduled minutes between corridor timepoints |
| `corr_timepoint_profile.csv` | cumulative scheduled vs observed minutes along the timepoint chain per route / direction / period |
| `corr_link_pings.csv` | snapped AVL pings per on-US-9 stop-to-stop link: count, vehicles, median moving mph, stopped share |
| `corr_road_bins.parquet` | snapped pings per direction x 0.05 mi bin x period (the dashboard's snapped-ping layer) |

Weekday near-full traversals (>= 75% of the corridor):

| Direction | Period | Trips | Observed median | Scheduled | Speed |
|---|---|---|---|---|---|
| Northbound | AM peak | 309 | 58 min | 60 | 26 mph |
| Northbound | Midday | 443 | 68 min | 65 | 22 mph |
| Northbound | PM peak | 308 | 69 min | 65 | 22 mph |
| Southbound | AM peak | 133 | 60 min | 56 | 25 mph |
| Southbound | Midday | 319 | 70 min | 67 | 22 mph |
| Southbound | PM peak | 462 | 67 min | 68 | 22 mph |

- Midday and PM corridor runs take 3-4 min longer than scheduled; early
  morning runs are 4-7 min faster. The schedule is close to observed medians
  but the p90 is 15-20 min above the median in every period.
- Slowest segments per mile are the terminal approaches (Lakewood Bus
  Terminal), the Freehold downtown loop (Rt-79 / Park Ave / Main St), the
  Freehold Raceway Mall entry, and the Union Hill Rd Park & Ride block.
  Mid-corridor US-9 segments run 25-35 mph.

### Segment selection and export
The dashboard's corridor tab lets you click segments (or two stops for a
span) and computes travel time for trips that cover the whole selection,
client-side, from the embedded per-trip segment times (265k records). It
downloads per-trip times, per-route summaries, trip totals, the AVL ping
summary per link, and a `selection.json`. `njt_export_selection.py` takes
that JSON and writes the same tables plus every raw AVL ping inside the
selected links (from `corr_pings.parquet`).

## 5. Dashboard (`njt_build_dashboard.py`)

`outputs/reports/njt_mar2025/njt_dashboard.html` is a single self-contained
page built from `html/njt_dashboard_template.html`. It embeds stop
performance for every route x direction x day type x period, load profiles,
OTP by hour, daily OTP, trip-level records and a 0.001-degree grid of AVL
pings (count, vehicles, median moving speed, stopped share) for all days,
each weekday period, and weekends. The layout is a full-height map (60%)
beside a scrollable chart column (40%); the Filters button slides out a 20%
drawer. Filters, tab, drawer state and segment selection live in the URL
hash; download buttons export the filtered tables as CSV.

## 6. Modeling-ready tables already produced

| File | Grain | Use |
|---|---|---|
| `data/processed/njt_mar2025/apc.parquet` | trip x stop | dwell, load, boarding models |
| `data/processed/njt_mar2025/apc_trips.parquet` | trip | end-to-end travel time, reliability |
| `data/processed/njt_mar2025/apc_segments.parquet` | consecutive stop pair | segment travel time / speed |
| `data/processed/njt_mar2025/avl_clean.parquet` | ping (+ gap, step miles, GPS mph, `speed_mph`) | trajectory, corridor speed |
| `data/processed/njt_mar2025/corr_pings.parquet` | corridor ping (mile position, direction, mph) | segment-level AVL analysis, selection export |

| `data/processed/njt_mar2025/perf_trips.parquet` | trip (+ origin/destination OTP, period) | reliability models |
| `data/processed/njt_mar2025/perf_stops*.parquet` | route x direction x stop (x day type x period) | stop-level models, dashboard |
| `data/processed/njt_mar2025/perf_load.parquet` | route x direction x pattern x period x stop | load / capacity analysis |

## 7. Suggested next steps
1. Join AVL pings to APC trips (section 3) and compare GPS-derived stop
   arrivals with APC `arr_time` to quantify APC timestamp accuracy.
2. Define the TSP corridor as an ordered set of US-9 intersections and compute
   intersection-to-intersection travel times per trip from AVL.
3. Build a segment travel-time model with hour, direction, load, and stop
   activity as features, using `apc_segments.parquet`.
4. Ask the vendor for the `msg_type` code table and for the `deviation`
   population rule.
