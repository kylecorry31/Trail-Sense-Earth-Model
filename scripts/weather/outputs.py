"""
The outputs agreed for the component forecast, from the station reports in each time bucket of each sample:
- wet: any precipitation, and snow: most of the precipitation reports are snow, ice or pellets (known when it is wet)
- wind: the peak of the sustained wind and gust in knots, in bins below 14, 14 to 20, 20 to 25 and 25 or more
- cloud: the most common sky cover report (ties go to the cloudier), in bins clear or few, scattered, broken, overcast
- thunder: thunder at the station
- storm: the current storm label (thunder, a gust of 35 knots, or 6 mm of precipitation in a report)
- heavy: 6 mm of precipitation in a report, or a heavy precipitation code. heavy_depth is the same where the station
  reports precipitation depth, and unknown elsewhere
- tmax, tmin: the warmest and coldest temperature in the next 24 hours, as degrees above the daily normal less the
  station's mean of that difference (so neither a warm year nor the normals' error at the station is learned), in 2
  degree bins from below -6 to 6 or more
"""
from datetime import datetime

import numpy as np

from scripts.weather import components as wc, stations as weather_stations
from scripts.weather.stations import Weather, number

BUCKETS = {"a": ((0, 3), (3, 12), (12, 24)), "c": ((0, 6), (6, 24))}
STORM_BUCKETS = ((0, 3), (0, 6), (3, 12), (0, 12))
HEAVY_BUCKETS = ((0, 3), (3, 12), (12, 24))
PERSISTENCE_BUCKETS = ((0, 1), (1, 3))
TEMPERATURE_BUCKETS = ((0, 24),)
ALL_BUCKETS = tuple(sorted({b for buckets in (*BUCKETS.values(), STORM_BUCKETS, HEAVY_BUCKETS, PERSISTENCE_BUCKETS,
                                              TEMPERATURE_BUCKETS) for b in buckets}))
TEMPERATURES = ("tmax", "tmin")
TEMPERATURE_EDGES = (-6, -4, -2, 0, 2, 4, 6)
EDGES = {"wind": (14, 20, 25), "cloud": (2, 3, 4), "tmax": TEMPERATURE_EDGES, "tmin": TEMPERATURE_EDGES}
BINNED = tuple(EDGES)
KINDS = ("wet", "snow", "wind", "cloud", "thunder", "storm", "heavy", "heavy_depth", "tmax", "tmin")
HEAVY_MM = 6
TEMPERATURE_REPORTS = 6
CURRENT_REPORT_SECONDS = 5400


def observation_values(observations):
    weather = [Weather(o) for o in observations]
    wet = np.array([w.wet for w in weather], float)
    return dict(
        wet=wet,
        wet_frozen=np.array([w.wet and w.snow for w in weather], float),
        wind=np.array([max(number(o["gust_kt"]), number(o["wind_kt"])) for o in observations]),
        cloud=np.array([wc.SKY_CATEGORY.get(o["sky_cover"], np.nan) for o in observations]),
        thunder=np.array([float(w.thunder) for w in weather]),
        storm=np.array([float(w.storm) for w in weather]),
        heavy=np.array([float(number(o["precipitation_mm"]) >= HEAVY_MM
                              or any(c.startswith("+") for c in wc.precipitation_codes(o, False)))
                        for o in observations]),
        temperature=np.array([float(o["temperature_c"]) if o["temperature_c"] != "" else np.nan
                              for o in observations]),
    )


def count_between(flags, start, end):
    cumulative = np.concatenate([[0.0], np.cumsum(flags)])
    return cumulative[end] - cumulative[start]


def window_extreme(values, start, end, largest):
    """The largest or smallest value in each window, and how many values the window has"""
    fill = -np.inf if largest else np.inf
    padded = np.append(np.where(np.isnan(values), fill, values), fill)
    interleaved = np.empty(2 * len(start), int)
    interleaved[0::2], interleaved[1::2] = np.minimum(start, len(values)), np.minimum(end, len(values))
    extreme = (np.maximum if largest else np.minimum).reduceat(padded, interleaved)[0::2]
    return extreme, count_between(~np.isnan(values), start, end)


def row_targets(rows):
    """
    ({(kind, bucket): (value, known)} for every kind and bucket, each an array over rows; the value is the peak, the
    category, the anomaly or the 0/1 label), the stations that report precipitation depth, and the report each row
    could see now: {wet, wind, thunder: (value, known)}
    """
    targets = {(kind, bucket): (np.zeros(len(rows)), np.zeros(len(rows), bool))
               for kind in KINDS for bucket in ALL_BUCKETS}
    now = {name: (np.zeros(len(rows)), np.zeros(len(rows), bool)) for name in ("wet", "wind", "thunder")}
    by_station = {}
    for i, r in enumerate(rows):
        by_station.setdefault(r["station"], []).append(i)
    reports_depth = set()
    for station, indices in by_station.items():
        observations = weather_stations.load_observations(station)
        depth_station = any(o["precipitation_mm"] != "" for o in observations)
        if depth_station:
            reports_depth.add(station)
        times = np.array([datetime.fromisoformat(o["time"].replace("Z", "+00:00")).timestamp() for o in observations])
        values = observation_values(observations)
        starts = np.array([rows[i]["t"].timestamp() for i in indices])
        latest = np.searchsorted(times, starts, side="right") - 1
        fresh = (latest >= 0) & (starts - times[np.maximum(latest, 0)] <= CURRENT_REPORT_SECONDS)
        for name in now:
            now[name][0][indices] = np.where(fresh, values[name][np.maximum(latest, 0)], 0)
            now[name][1][indices] = fresh
        for bucket in ALL_BUCKETS:
            lo, hi = bucket
            start = np.searchsorted(times, starts + lo * 3600, side="left" if lo == 0 else "right")
            end = np.searchsorted(times, starts + hi * 3600, side="right")
            boundaries = np.column_stack([start, end])
            for kind in ("wet", "wind", "thunder", "storm", "heavy"):
                peak, seen = wc.bucket_values(values[kind], boundaries, "peak")
                targets[(kind, bucket)][0][indices] = peak[:, 0]
                targets[(kind, bucket)][1][indices] = seen[:, 0]
                if kind == "heavy":
                    targets[("heavy_depth", bucket)][0][indices] = peak[:, 0]
                    targets[("heavy_depth", bucket)][1][indices] = seen[:, 0] & depth_station
            category, seen = wc.bucket_values(values["cloud"], boundaries, "cloud")
            targets[("cloud", bucket)][0][indices] = category[:, 0]
            targets[("cloud", bucket)][1][indices] = seen[:, 0]
            wet_reports = count_between(values["wet"], start, end)
            frozen_reports = count_between(values["wet_frozen"], start, end)
            targets[("snow", bucket)][0][indices] = frozen_reports * 2 > wet_reports
            targets[("snow", bucket)][1][indices] = wet_reports > 0
            if bucket in TEMPERATURE_BUCKETS:
                for kind, normal, largest in (("tmax", "high", True), ("tmin", "low", False)):
                    extreme, count = window_extreme(values["temperature"], start, end, largest)
                    enough = count >= TEMPERATURE_REPORTS
                    anomaly = extreme - np.array([rows[i][normal] for i in indices])
                    if enough.any():
                        anomaly = anomaly - anomaly[enough].mean()
                    targets[(kind, bucket)][0][indices] = np.where(enough, anomaly, 0)
                    targets[(kind, bucket)][1][indices] = enough
    return targets, reports_depth, now


def bin_of(kind, value):
    return np.searchsorted(EDGES[kind], value, side="right")


def output_name(kind, bucket, b=0):
    return f"{kind}_{bucket[0]}_{bucket[1]}h" + (f"_bin{b}" if b else "")


def networks(variant):
    """{network: [(kind, bucket, bin)]}, where bin is 0 for a yes or no output and 1 up for the explicit bins"""
    buckets = BUCKETS[variant]
    explicit = lambda kind, bucket: [(kind, bucket, b) for b in range(1, len(EDGES[kind]) + 1)]
    return {
        "precipitation": [(kind, bucket, 0) for bucket in buckets for kind in ("wet", "snow")],
        "wind": [s for bucket in buckets for s in explicit("wind", bucket)],
        "cloud": [s for bucket in buckets for s in explicit("cloud", bucket)],
        "thunder": [("thunder", bucket, 0) for bucket in buckets],
        "storm": [("storm", bucket, 0) for bucket in STORM_BUCKETS],
        "heavy_depth": [("heavy_depth", bucket, 0) for bucket in HEAVY_BUCKETS],
        "temperature": [s for kind in ("tmax", "tmin") for bucket in TEMPERATURE_BUCKETS for s in explicit(kind, bucket)],
    }


def current_conditions_networks():
    return {
        "now_precipitation": [("wet", bucket, 0) for bucket in ((1, 3), (3, 12))],
        "now_wind": [("wind", bucket, b) for bucket in ((1, 3), (3, 12)) for b in range(1, len(EDGES["wind"]) + 1)],
        "now_storm": [("storm", bucket, 0) for bucket in ((1, 3), (3, 12))],
    }


def softmax_groups(specs):
    groups = {}
    for kind, bucket, b in specs:
        if b:
            groups.setdefault((kind, bucket), []).append(output_name(kind, bucket, b))
    return list(groups.values())


def label_matrix(specs, targets):
    columns, masks = [], []
    for kind, bucket, b in specs:
        value, known = targets[(kind, bucket)]
        columns.append(bin_of(kind, value) == b if b else value > 0)
        masks.append(known)
    return np.column_stack(columns).astype(float), np.column_stack(masks)


LATITUDE_BANDS = (("tropics", 0, 23.5), ("subtropics", 23.5, 35), ("mid latitude", 35, 55), ("high latitude", 55, 91))


def latitude_bands(rows):
    """{band: the rows at stations in the band}, by the absolute latitude"""
    latitude = np.abs(np.array([r["latitude"] for r in rows], float))
    return {name: (latitude >= low) & (latitude < high) for name, low, high in LATITUDE_BANDS}


def view(specs, j, targets, matrix):
    """The label, observed, known and chance of an output, from a matrix of the chance of every output"""
    kind, bucket, b = specs[j]
    value, known = targets[(kind, bucket)]
    if b:
        above = [i for i, (k, bk, bin_) in enumerate(specs) if k == kind and bk == bucket and bin_ >= b]
        return f"{kind} {bucket[0]}-{bucket[1]}h at least bin {b}", bin_of(kind, value) >= b, known, \
            matrix[:, above].sum(1)
    return output_name(kind, bucket), value > 0, known, matrix[:, j]
