"""US-9 corridor geometry shared by njt_corridor.py and njt_corridor_pings.py.

All distances are in **miles**. The centreline runs south -> north from
Lakewood Bus Terminal to Old Bridge Park & Ride and is taken from the route
139 timepoints on US-9.
"""

import numpy as np

MI_PER_KM = 0.621371
FT_PER_MI = 5280.0

US9_CENTERLINE = [
    (40.09101, -74.21257),   # Lakewood Bus Terminal
    (40.15518, -74.22972),   # Aldrich Rd
    (40.18549, -74.24956),   # West Farms Rd
    (40.19654, -74.25331),   # Howell garage
    (40.21029, -74.25847),   # Strickland Rd P&R
    (40.22141, -74.26719),   # Adelphia Rd
    (40.24551, -74.28229),   # Freehold Mall (Rt 33)
    (40.27450, -74.29415),   # Schibanoff Rd
    (40.31309, -74.30426),   # Gordon's Corner
    (40.33885, -74.30703),   # Union Hill Rd
    (40.36438, -74.30490),   # Texas Rd
    (40.39547, -74.30723),   # Ticetown Rd
    (40.41615, -74.30489),   # Jake Brown Rd
    (40.43492, -74.30161),   # Perrine Rd
    (40.44622, -74.29946),   # Old Bridge Park & Ride
]
BOX = dict(lat_min=40.08, lat_max=40.46, lon_min=-74.36, lon_max=-74.18)
LAT0, LON0 = 40.27, -74.27
KX = 111.32 * np.cos(np.radians(LAT0)) * MI_PER_KM   # miles per degree longitude
KY = 110.57 * MI_PER_KM                              # miles per degree latitude


def to_xy(lat, lon):
    """Local equirectangular projection to miles east / north of (LAT0, LON0)."""
    return (np.asarray(lon, float) - LON0) * KX, (np.asarray(lat, float) - LAT0) * KY


def project_onto_centerline(lat, lon):
    """Return (pos_mi along the centreline, offset_mi from it, bearing_deg of
    the centreline at the projection; 0 = north, clockwise) for point arrays."""
    px, py = to_xy(lat, lon)
    cx, cy = to_xy([p[0] for p in US9_CENTERLINE], [p[1] for p in US9_CENTERLINE])
    seg_len = np.hypot(np.diff(cx), np.diff(cy))
    cum = np.concatenate([[0], np.cumsum(seg_len)])
    bearings = (np.degrees(np.arctan2(np.diff(cx), np.diff(cy))) + 360) % 360
    best_d = np.full(px.shape, np.inf)
    best_pos = np.zeros(px.shape)
    best_b = np.zeros(px.shape)
    for i in range(len(cx) - 1):
        dx, dy = cx[i + 1] - cx[i], cy[i + 1] - cy[i]
        t = np.clip(((px - cx[i]) * dx + (py - cy[i]) * dy) / (seg_len[i] ** 2), 0, 1)
        d = np.hypot(px - (cx[i] + t * dx), py - (cy[i] + t * dy))
        better = d < best_d
        best_d = np.where(better, d, best_d)
        best_pos = np.where(better, cum[i] + t * seg_len[i], best_pos)
        best_b = np.where(better, bearings[i], best_b)
    return best_pos, best_d, best_b


def haversine_mi(la1, lo1, la2, lo2):
    la1, lo1, la2, lo2 = map(np.radians, (la1, lo1, la2, lo2))
    a = np.sin((la2 - la1) / 2) ** 2 + np.cos(la1) * np.cos(la2) * np.sin((lo2 - lo1) / 2) ** 2
    return 2 * 3958.8 * np.arcsin(np.sqrt(a))
