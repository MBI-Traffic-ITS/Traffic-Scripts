# NJ Transit bus data, September 2026: dataset notes

Source folder: `data/raw/NJ Transit Bus Data/Sep 2026/`. Both files cover
**1 to 30 September 2026** (the AVL file is cut at UTC midnight, so in local
time it runs 31 Aug 20:00 to 29 Sep 20:00; the evening of 29 Sep and all of
30 Sep have APC records but no pings).

| File | What it is | Rows | Grain |
|---|---|---|---|
| `sept_rc_extraction_20261021172150/rc_extraction_20261021172150.csv` | APC stop events | 370,621 | one row per trip x stop |
| `rdtp_rt9/rdtp_rt9.csv` | AVL GPS pings inside the US-9 box | 2,827,658 raw, 2,741,210 after de-duplication | one row per vehicle ping, ~30 s apart |

Build everything with `python scripts/python/njt_pipeline.py --dataset sep2026`
(about two minutes). Tables land in `outputs/reports/njt_sep2026/`, figures in
`outputs/figures/njt_sep2026/`, the dashboard at
`html/njt_dashboard_sep2026.html` (33 MB).

Where the delay comes from (bus stops vs signals vs traffic, and the
comparison with INRIX) is in `njt_delay_causes.md`.

The spring-2025 notes (`njt_mar2025_data_notes.md`) describe the columns,
timepoint pseudo-stops, the balanced boarding counts and the other quirks.
Everything there still applies; this file only records what is different and
what the new month shows.

## 1. Differences from the spring 2025 extract

- **APC comes as CSV, not Excel**, with two extra columns `garage_id` /
  `garage_name` (Howell 82%, Newton 18% = route 404, Academy 25 rows). The
  ingest keeps them. Times are `HH:MM` / `HH:MM:SS` strings.
- **AVL has no `MESSAGEHEADERID` / `MESSAGETYPE` columns.** `njt_ingest.py`
  fills `msg_id` with the row number and `msg_type` with 1 so the processed
  schema matches. 10 rows carry a non-numeric vehicle id (`HH-3072`) and get
  a null vehicle.
- `HEADERTIME` is still UTC (quietest ping hours 06-07 UTC; 95% of corridor
  trips match their bus's pings after the shift). `SPEED` is still km/h
  (GPS-derived / reported ratio 1.05). Same bounding box as before.
- 3% of raw AVL rows are exact duplicates (4% in 2025).
- **Coverage is much larger.** 233 weekday trips per day against 154 in
  spring 2025, and route 139 alone has 125 trips/day against 78. Routes 130,
  132 and 136 have three times the trips. Treat the ridership totals as a
  coverage change (more APC-equipped buses or a fuller extract), not as
  growth, until NJT confirms what share of the fleet is in each extract.

## 2. Coverage and key numbers

- 30 service days, 8 routes, 6,107 trips, 209 buses, 482 stops, 62 patterns.
- Route 139 is 62% of trips and 70% of boardings; then 404, 67, 64.
  Route 404 (Cherry Hill - Philadelphia) is again unrelated to the corridor.
- AVL: 353 vehicles, median 30 s between pings, 99% of gaps under 60 s.
  168 of the 209 APC buses appear in the AVL feed; 4,882 of the 5,855 APC
  trips inside the AVL window are on a vehicle with pings.
- Arrival/departure missing for 4.5% of stop rows; 99.5% of trips have a
  usable end-to-end travel time; 6% of trips dip to a negative running load.

| Metric | Sep 2026 | Spring 2025 |
|---|---|---|
| Weekday boardings per day (all routes) | 7,853 | 4,920 |
| Weekend boardings per day | 3,605 | 3,398 |
| Route 139 median observed vs scheduled end-to-end | 98 vs 88 min | 95 vs 88 min |
| Route 64 | 152 vs 145 min | 144 vs 139 min |
| Route 67 | 176 vs 170 min | 170 vs 170 min |
| Median stop-to-stop segment | 56 s, 0.45 mi, 27.5 mph | 53 s, 0.39 mi, 27 mph |

## 3. What the month shows

### On-time performance (timepoints, window -1 / +5 min)
- **Inbound is stable, outbound got worse.** Route 139 inbound is 66%
  on time (63% in 2025); 139 outbound fell from 40% to 31% on time with 57%
  late and a median deviation of 6.6 min (3.7 min in 2025). Route 130
  outbound went from 40% late to 64% late; 132 outbound is 73% late and 136
  outbound 79% late, with median deviations of 14-16 min.
- The worst timepoints are all **132 outbound along US-9** (Schibanoff,
  Gordons Corner, Freehold Mall, Adelphia, Casino Dr: 5-13% on time) and
  **64 inbound in Jersey City** (Grove St, Columbus/Hudson, Newport PATH).
- Trips leave their origin on time (139 inbound 90%, 64 inbound 91%) and
  arrive late (139 inbound 62% late at the destination, median 8.9 min;
  139 outbound 76% late, median 11.7 min). Delay accumulates en route, as
  before.
- Route 132 outbound dwells **10-11 minutes at Strickland Rd Park/Ride**
  (median 672 s at the pseudo-stop, 604 s at the named stop, 175 trips).
  That looks like a scheduled layover or a recovery point, not passenger
  activity (0.03 boardings per trip). Check before using it as dwell.

### Loads
- Weekday peak loads are higher than in spring: 139 inbound AM mean load
  43 (p90 60) at Old Bridge Park/Ride northbound; 139 outbound PM mean 45
  (p90 59) at Old Bridge; 64 inbound AM mean 33 (p90 50). Seated capacity
  is 57, so the p90 trips are at or above a seated load on the US-9 stretch
  north of Old Bridge.

### US-9 corridor (Lakewood Bus Terminal to Old Bridge Park/Ride, 25.9 mi)
- 4,829 corridor traversals of 2 mi or more, 2,769 near-full; 4,590 runs
  matched to AVL pings (95%) with a median of 104 pings per run.
- Weekday medians are within a minute or two of spring 2025 in every period.
  Northbound PM entries take 72 min median (p90 91) against 65 scheduled;
  southbound AM 65 min (p90 80) against 58 scheduled. Early-morning runs are
  51 min northbound and 49 southbound.
- The timepoint-to-timepoint chain runs almost exactly to schedule in the
  midday and PM periods (observed/scheduled 1.0-1.1); the lateness comes
  from before the corridor (New York side) rather than from US-9 itself.
- Slowest weekday PM links (minutes per mile, n >= 50): the Lakewood Bus
  Terminal approach in both directions (7.9-8.2 min/mi), the Freehold Center
  loop via RT-79 and Park Ave (6.0-6.3), and the southbound approach to
  Union Hill Rd Park/Ride (5.2).
- Weekday AVL speeds on the corridor box are 1-2 mph lower than in 2025 in
  most hours (median moving speed 28-30 mph in daytime, 35 mph overnight).

## 4. Open questions for NJT
- Why does the Sep 2026 extract carry 50% more trips per day than the spring
  2025 one? Fleet share of APC equipment, or a different query?
- Is the 10-minute Strickland Rd stop on 132 outbound a scheduled layover?
- Could the AVL export include `MESSAGETYPE` again, so door/stop events can
  be separated from periodic location messages?
