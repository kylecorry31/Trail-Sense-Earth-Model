"""
The outputs of the weather model, from the station reports in each window after each sample, each as NWS defines the
condition it shows on its forecast:
- wet: measurable precipitation, 0.25 mm (0.01 in) in total. Where no report in the window gives a depth (most stations
  outside the US), any precipitation code stands in
- snow: of the reports with precipitation, most are snow, ice or pellets (known where it is wet)
- wind: NWS windy, a sustained wind of 20 mph, or a gust of 35 knots (40 mph, where twigs and small branches break)
- cloud: the mean sky cover in eighths (clear 0, few 1.5, scattered 3.5, broken 6, overcast 8), in the NWS categories
  clear 0, mostly clear 1 to 2, partly cloudy 3 to 4, and mostly cloudy or cloudy 5 to 8 eighths
- thunder: thunder at the station
- storm: what NWS issues an advisory for, or a thunderstorm: thunder, Wind Advisory wind (sustained 31 mph or a 46 mph
  gust), heavy precipitation (a + code or 0.30 in in an hour) or freezing rain or drizzle
- tmax, tmin: the warmest and coldest temperature in the next 24 hours, as degrees above the daily normal less the
  station's mean of that difference (so neither a warm year nor the normals' error at the station is learned), in 2
  degree bins from below -6 to 6 or more
A window is known where at least half of its hours have a report. The first window includes the conditions reported at the
time of the sample, but not the precipitation depth reported then, which fell in the hour before it.
"""
from datetime import datetime

import numpy as np

from scripts.weather import components as wc, stations as weather_stations
from scripts.weather.stations import FROZEN_CODES, PRECIPITATION_CODES, number

WINDOWS = ((0, 3), (3, 6), (6, 14))
WINDOW_HOURS = max(end for _, end in WINDOWS)
TEMPERATURE_BUCKETS = ((0, 24),)
TEMPERATURES = ("tmax", "tmin")
TEMPERATURE_EDGES = (-6, -4, -2, 0, 2, 4, 6)
EDGES = {"cloud": (0.5, 2.75, 4.5), "tmax": TEMPERATURE_EDGES, "tmin": TEMPERATURE_EDGES}
WINDOW_KINDS = ("wet", "snow", "wind", "cloud", "thunder", "storm")
MEASURABLE_MM = 0.25
KNOTS_PER_MPH = 1 / 1.15078
WINDY_KNOTS = 20 * KNOTS_PER_MPH
WINDY_GUST_KNOTS = 35
ADVISORY_SUSTAINED_KNOTS = 27
ADVISORY_GUST_KNOTS = 40
HEAVY_MM_PER_HOUR = 7.6
OKTAS = {0: 0.0, 1: 1.5, 2: 3.5, 3: 6.0, 4: 8.0}
TEMPERATURE_REPORTS = 6


def advisory_storm(observation, codes):
    """Whether the conditions of a report are a storm, apart from the depth of its precipitation"""
    precipitation = [c for c in codes if any(p in c for p in PRECIPITATION_CODES)]
    return (any("TS" in c for c in codes)
            or number(observation["wind_kt"]) >= ADVISORY_SUSTAINED_KNOTS
            or number(observation["gust_kt"]) >= ADVISORY_GUST_KNOTS
            or any(c.startswith("+") for c in precipitation)
            or any("FZ" in c for c in precipitation))


def optional(observations, column):
    return np.array([float(o[column]) if o[column] != "" else np.nan for o in observations])


def precipitation_depths(observations, source):
    depths = optional(observations, "precipitation_mm")
    # WHY: The ASOS files leave trace precipitation blank, which is less than a measurable depth
    return np.nan_to_num(depths) if source == "asos" else depths


def observation_values(observations, source):
    codes = [[c for c in o["weather"].split() if not c.startswith("VC")] for o in observations]
    wet_code = np.array([any(p in c for c in cs for p in PRECIPITATION_CODES) for cs in codes], float)
    frozen = np.array([any(f in c for c in cs for f in FROZEN_CODES) for cs in codes], float)
    return dict(
        depth=precipitation_depths(observations, source),
        wet_codes=wet_code,
        frozen_codes=wet_code * frozen,
        thunder=np.array([any("TS" in c for c in cs) for cs in codes], float),
        storm=np.array([advisory_storm(o, cs) for o, cs in zip(observations, codes)], float),
        wind=optional(observations, "wind_kt"),
        gust=optional(observations, "gust_kt"),
        oktas=np.array([OKTAS.get(wc.SKY_CATEGORY.get(o["sky_cover"], -1), np.nan) for o in observations]),
        temperature=optional(observations, "temperature_c"),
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


def hour_values(values, times, starts):
    """{field: (samples, WINDOW_HOURS)}: what the reports in each hour after each sample show (peaks are -inf in an
    hour without a value)"""
    def peak(field, start, end):
        extreme, count = window_extreme(values[field], start, end, True)
        return np.where(count > 0, extreme, -np.inf)

    hours = {}
    for h in range(WINDOW_HOURS):
        after_start = np.searchsorted(times, starts + h * 3600, side="right")
        start = np.searchsorted(times, starts, side="left") if h == 0 else after_start
        end = np.searchsorted(times, starts + (h + 1) * 3600, side="right")
        hour = dict(
            reports=end - start,
            depth=peak("depth", after_start, end),
            depth_reports=count_between(~np.isnan(values["depth"]), after_start, end),
            wind=peak("wind", start, end),
            gust=peak("gust", start, end),
            oktas=count_between(np.nan_to_num(values["oktas"]), start, end),
            okta_reports=count_between(~np.isnan(values["oktas"]), start, end),
        )
        for field in ("wet_codes", "frozen_codes", "thunder", "storm"):
            hour[field] = count_between(values[field], start, end)
        for field, value in hour.items():
            hours.setdefault(field, np.zeros((len(starts), WINDOW_HOURS)))[:, h] = value
    return hours


def window_values(hours, window):
    """{kind: (value, known)} over the hours of window; cloud's value is the mean sky cover in eighths"""
    inside = slice(*window)
    total = lambda field: hours[field][:, inside].sum(1)
    peak = lambda field: hours[field][:, inside].max(1)
    known = (hours["reports"][:, inside] > 0).sum(1) * 2 >= window[1] - window[0]
    depth_known = total("depth_reports") > 0
    depth = np.where(np.isinf(hours["depth"][:, inside]), 0, hours["depth"][:, inside]).sum(1)
    wet_codes, frozen = total("wet_codes"), total("frozen_codes")
    wet = np.where(depth_known, depth >= MEASURABLE_MM, wet_codes > 0)
    storm = (total("storm") > 0) | (peak("depth") >= HEAVY_MM_PER_HOUR)
    wind, gust = peak("wind"), peak("gust")
    okta_reports = total("okta_reports")
    return {
        "wet": (wet.astype(float), known),
        "snow": ((frozen * 2 > wet_codes).astype(float), known & wet & (wet_codes > 0)),
        "wind": (((wind >= WINDY_KNOTS) | (gust >= WINDY_GUST_KNOTS)).astype(float), known & ~np.isinf(wind)),
        "cloud": (total("oktas") / np.maximum(okta_reports, 1), known & (okta_reports > 0)),
        "thunder": ((total("thunder") > 0).astype(float), known),
        "storm": (storm.astype(float), known),
    }


def row_targets(rows):
    """
    {(kind, window): (value, known)} for every kind and window, each an array over rows; the value is the 0/1 label, the
    mean sky cover in eighths, or the temperature anomaly
    """
    targets = {(kind, window): (np.zeros(len(rows)), np.zeros(len(rows), bool))
               for kind in WINDOW_KINDS for window in WINDOWS}
    targets.update({(kind, bucket): (np.zeros(len(rows)), np.zeros(len(rows), bool))
                    for kind in TEMPERATURES for bucket in TEMPERATURE_BUCKETS})
    sources = {series_id: source for series_id, source, *_ in weather_stations.SERIES}
    by_station = {}
    for i, r in enumerate(rows):
        by_station.setdefault(r["station"], []).append(i)
    for station, indices in by_station.items():
        observations = weather_stations.load_observations(station)
        times = np.array([datetime.fromisoformat(o["time"].replace("Z", "+00:00")).timestamp() for o in observations])
        values = observation_values(observations, sources[station])
        starts = np.array([rows[i]["t"].timestamp() for i in indices])
        hours = hour_values(values, times, starts)
        for window in WINDOWS:
            for kind, (value, known) in window_values(hours, window).items():
                targets[(kind, window)][0][indices] = value
                targets[(kind, window)][1][indices] = known
        for lo, hi in TEMPERATURE_BUCKETS:
            start = np.searchsorted(times, starts + lo * 3600, side="left")
            end = np.searchsorted(times, starts + hi * 3600, side="right")
            for kind, normal, largest in (("tmax", "high", True), ("tmin", "low", False)):
                extreme, count = window_extreme(values["temperature"], start, end, largest)
                enough = count >= TEMPERATURE_REPORTS
                anomaly = extreme - np.array([rows[i][normal] for i in indices])
                if enough.any():
                    anomaly = anomaly - anomaly[enough].mean()
                targets[(kind, (lo, hi))][0][indices] = np.where(enough, anomaly, 0)
                targets[(kind, (lo, hi))][1][indices] = enough
    return targets


def bin_of(kind, value):
    return np.searchsorted(EDGES[kind], value, side="right")


def output_name(kind, bucket, b=0):
    return f"{kind}_{bucket[0]}_{bucket[1]}h" + (f"_bin{b}" if b else "")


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
