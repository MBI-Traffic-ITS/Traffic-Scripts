# Where and why buses lose time on US-9: stops vs signals vs traffic

`njt_delay_causes.py` splits the time a bus loses on US-9 into three places:
at the **bus stops** it serves, at **signalised intersections**, and **in
between**. `njt_us9_signals.py` supplies the signal locations. The result is
the dashboard's first tab, **Delay diagnosis**, and two charts on the
**Bus vs traffic** tab.

## Run

```
python scripts/python/njt_us9_signals.py     # once; shared by all datasets (needs internet for cross-street names)
python scripts/python/njt_delay_causes.py    # after njt_run_profiles.py (and inrix_bus_compare.py when INRIX is available)
python scripts/python/njt_build_dashboard.py
```

`njt_pipeline.py` runs `delay_causes` after `inrix_bus_compare` and builds the
signal file first when it is missing.

## Inputs

| Input | From | Used for |
|---|---|---|
| `corr_runs`, `corr_run_pings` | `njt_run_profiles.py` | one speed-and-position trace per matched run (pings about 30 s apart) |
| `corr_segments`, `corr_locs` | `njt_corridor.py` | the stops each run serves and the APC dwell of each visit |
| `data/external/us9_signals.geojson` | `njt_us9_signals.py` | 45 signalised intersections with a mile position; 35 of them carry an OSM cross-street name, the rest fall back to an INRIX intersection label, a nearby stop name or `signal at mile X.X` |
| `inrix_bus_pairs`, INRIX `segments.geojson` | `inrix_bus_compare.py`, `inrix_prep.py` | optional: general-traffic time of the same segment and 15-minute slot |

**Signals** are the `highway=traffic_signals` nodes on the US-9 ways already
cached in `us9_osm_raw.json`. OSM maps one node per carriageway, so nodes
within 0.06 mi along the road are merged into one intersection. Cross-street
names come from a second Overpass query (cached in
`us9_signal_ways_raw.json`); the ten signals without one take the nearest
INRIX intersection label or stop name. `us9_signals.geojson` is 9 KB and is
ignored by `.gitignore` like every geojson; force-add it next to
`us9_road.geojson` if it should be versioned.

## Method

All thresholds are constants in `njt_common.py`.

1. **Unimpeded bus speed** per direction and 0.1 mi bin: the 85th percentile
   of moving ping speeds within 0.2 mi (clipped to 15-60 mph). Delay is
   measured against the bus's own free run, not against cars. The median is
   43 mph in both directions. Pings are about 30 s apart (median 30 s,
   99% within 2 min), so a single short stop is resolved statistically across
   runs, not as a single event per run.
2. **Interval delay.** Every pair of consecutive pings of a run (gap of
   120 s or less) is an interval. Delay = time taken minus distance at the
   unimpeded speed, never negative.
3. **Where.** If the slower of the two pings is at 5 mph or less, the delay
   sits at that ping. Otherwise it can be anywhere in the interval.
4. **Cause**, in this order:
   - **stop**: within 210 ft of a stop the run serves, and the APC recorded a
     dwell on that visit. Up to dwell + 15 s (braking and pulling away) per
     visit is stop delay. Dwell is capped at 900 s.
   - **signal**: what is left, when the place is between 630 ft before and
     160 ft after a signal.
   - **between**: everything else. This includes queues longer than the
     approach zone, slow traffic, driveways and turning traffic.

A stop next to a signal therefore splits by the APC dwell: the time beyond
the dwell is charged to the signal. A stop where the APC shows no dwell gets
no stop delay.

## Outputs

`data/processed/<dataset>/`:

| File | Grain |
|---|---|
| `delay_events.parquet` | one row per interval with delay: run, mile, seconds by cause, signal id, stop id |
| `delay_bins.parquet` | route x weekday/weekend x entry hour x direction x 0.1 mi bin: runs passing, seconds by cause |
| `delay_signals.parquet` | same keys x signal: runs through, runs losing 10 s or more, signal seconds |
| `delay_stops.parquet` | same keys x stop: runs serving, runs with a dwell, stop seconds, APC dwell seconds |
| `delay_tmc.parquet` | route x weekday/weekend x entry hour x INRIX segment: traversals, bus seconds, INRIX seconds, INRIX free-flow seconds, seconds by cause |
| `delay_meta.json` | parameters, unimpeded speed per bin, signal and stop lists |

`outputs/reports/<dataset>/delay_hotspots.csv` ranks weekday signals and stops
by seconds lost per run; `delay_summary.csv` gives minutes per run by
direction and period.

The tables hold sums (seconds and run counts) so the dashboard can combine
any routes, day types and hours and divide once. "Per run" figures add up
seconds lost / runs passing over the 0.1 mi bins with 10 or more runs, so
runs that cover only part of the corridor count correctly. The hour is the
hour a run entered the corridor.

## Dashboard

**Delay diagnosis** (first tab):

- five figures: minutes lost per run, the split by cause, and the delay of
  cars on the same stretch (INRIX median minus free-flow);
- three generated findings: the largest cause, the worst signal, the longest
  stop delay;
- *Where the time is lost*: seconds lost per run in each 0.1 mi, stacked by
  cause, with the cars' delay as a line and signals and stops marked;
- *Worst locations*: every signal and stop with its seconds lost per run.
  Signals also show the bus delay away from stops and the cars' delay on the
  INRIX segment that holds the approach, with a finding: **Cars delayed too**
  (cars lose at least 70% of what the bus loses) or **Bus delayed more than
  cars**. Stops show the APC dwell and whether they sit on the near side or
  far side of a signal;
- *When the time is lost*: minutes per run by hour, stacked by cause;
- map: each 0.1 mi coloured by its largest cause, width by seconds lost.

**Bus vs traffic** tab:

- *Why the bus takes longer than traffic*: a waterfall from the INRIX time
  to the bus time over the same segments and 15-minute slots. The steps are
  bus stops, signal and queue delay beyond what cars lose, and the gap
  between the bus's unimpeded speed and INRIX free-flow;
- *Speed along the corridor: bus pings vs INRIX*: bus speed from pings
  (0.3 mi moving window; with and without stop delay) against the INRIX speed
  per segment, with signals and stops marked.

## September 2026 results

4,590 matched runs, mile 4.1 to 21.8 (17.7 mi).

| Weekdays, all routes, both directions | Minutes per run | Share |
|---|---|---|
| Unimpeded run time | 24.7 | |
| Lost in total | 13.9 | |
| at bus stops | 5.4 | 39% |
| at signals | 6.3 | 45% |
| between | 2.2 | 16% |
| Cars' delay on the same stretch (INRIX) | 4.6 | |

- Buses lose 8.5 min per run at signals and in traffic; cars lose 4.6 min on
  the same stretch at the same times.
- Signal delay grows through the day: northbound 2.5 min per run early
  morning, 3.8 AM peak, 5.5 midday, 7.3 PM peak. Stop delay moves less
  (3.8 to 6.1 min).
- Worst signals on weekdays (seconds per run passing): Aldrich Rd northbound
  40 s (79% of runs lose 10 s or more), Elton Adelphia Rd southbound 34 s,
  Schanck Rd / South St southbound 28 s, Salem Hill Rd southbound 26 s,
  Texas Rd northbound 26 s, Taylors Mill Rd southbound 25 s.
- Longest stop delays: Union Hill Rd northbound 68 s (APC dwell 65 s),
  Gordon's Corner northbound 41 s, Freehold Mall northbound 32 s, Aldrich Rd
  southbound 31 s.
- Against INRIX in the same 15-minute slots, bus time is 1.56 times traffic
  time. Bus stops explain 43% of the gap (293 of 686 bus-hours). Signal and
  between delay is 393 bus-hours against 286 hours of traffic delay on the
  same traversals.

## Limits

- Pings are about 30 s apart (median 30 s, 99% within 2 min). A single short stop is not located run by
  run; the split is reliable in aggregate, not for one run.
- The signal zone is fixed. A queue longer than 630 ft is counted as
  "between".
- OSM is the only signal source. A signal missing from OSM turns its delay
  into "between"; check the list against the NJDOT signal inventory.
- The APC dwell decides stop delay. Balanced or missing APC times move delay
  between "stop" and the other two causes. Route 132's 10-minute dwell at
  Strickland Rd is capped at 900 s and shows as stop delay; it is probably a
  layover.
- The AVL extract covers about mile 4 to 22, so Lakewood and Old Bridge are
  outside the analysis.
- INRIX free-flow is the 5th percentile travel time, a faster reference than
  the bus's 85th percentile speed. The waterfall shows that difference as its
  own step ("lower cruising speed") instead of hiding it in the other causes.
