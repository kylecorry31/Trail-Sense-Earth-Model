"""
Experiment: a weather network that predicts how much of each weather component there will be in each time bucket,
instead of whether a condition will happen. Each (component, bucket) is a softmax over exclusive bins, and the chance of
at least a bin is the sum of the bins from there up. The bins are the categories and units the stations report.

Per bucket, from the reports in it:
- wind: the peak of the sustained wind and gust, in knots, in Beaufort scale bins (7, 11, 17, 22, 28 and 34 knots start
  gentle, moderate, fresh, strong, near gale and gale)
- rain: the peak intensity class (light, moderate, heavy) of the reports without snow, ice or pellets. A report's class
  is the stronger of its precipitation depth (METAR: light under 2.5 mm an hour, moderate under 7.6, else heavy) and its
  present weather code (the - and + marks, and moderate when it has none and the station reports no depth)
- snow: the peak intensity class of the reports with snow, ice or pellets, from the code marks (moderate with none)
- cloud: the most common sky cover report (ties go to the cloudier), clear, few, scattered, broken or overcast
- thunder: whether a report had thunder at the station
"""
from datetime import datetime

import numpy as np

from scripts.weather import stations as weather_stations
from scripts.weather.stations import FROZEN_CODES, PRECIPITATION_CODES, Weather, number

BUCKETS = {"a": ((0, 3), (3, 12), (12, 24)), "b": ((0, 3), (3, 6), (6, 12), (12, 24))}
COMPONENTS = ("wind", "rain", "snow", "cloud", "thunder")
EDGES = {"wind": (7, 11, 17, 22, 28, 34), "rain": (1, 2, 3), "snow": (1, 2, 3), "cloud": (1, 2, 3, 4), "thunder": (1,)}
BINS = {name: len(edges) + 1 for name, edges in EDGES.items()}
LABELS = {"wind": ("7 kt", "11 kt", "17 kt", "22 kt", "28 kt", "34 kt"), "rain": ("light", "moderate", "heavy"),
          "snow": ("light", "moderate", "heavy"), "cloud": ("few", "scattered", "broken", "overcast"),
          "thunder": ("thunder",)}
SKY_CATEGORY = {"CLR": 0, "SKC": 0, "NSC": 0, "FEW": 1, "SCT": 2, "BKN": 3, "OVC": 4, "VV": 4}
MEASURABLE_MM, MODERATE_MM, HEAVY_MM = 0.25, 2.5, 7.6
LIGHT, MODERATE, HEAVY = 1, 2, 3


def bucket_name(bucket):
    return f"{bucket[0]}_{bucket[1]}h"


def output_names(variant):
    """The softmax outputs (every bin but the lowest, which is the implicit none) of each (component, bucket)"""
    return [f"{component}_{bucket_name(bucket)}_bin{b}" for bucket in BUCKETS[variant] for component in COMPONENTS
            for b in range(1, BINS[component])]


def softmax_groups(variant):
    return [[f"{component}_{bucket_name(bucket)}_bin{b}" for b in range(1, BINS[component])]
            for bucket in BUCKETS[variant] for component in COMPONENTS if component != "thunder"]


def code_class(code, default):
    return HEAVY if code.startswith("+") else LIGHT if code.startswith("-") else default


def precipitation_codes(observation, frozen):
    return [c for c in observation["weather"].split() if not c.startswith("VC")
            and any(p in c for p in (FROZEN_CODES if frozen else PRECIPITATION_CODES))]


def rain_class(observation):
    depth = number(observation["precipitation_mm"])
    from_depth = HEAVY if depth >= HEAVY_MM else MODERATE if depth >= MODERATE_MM else LIGHT if depth >= MEASURABLE_MM else 0
    default = LIGHT if observation["precipitation_mm"] != "" else MODERATE
    return max([from_depth] + [code_class(c, default) for c in precipitation_codes(observation, False)])


def snow_class(observation):
    return max([code_class(c, MODERATE) for c in precipitation_codes(observation, True)], default=0)


def observation_values(observations):
    """The value of each observation for each component, with nan where it is unknown"""
    weather = [Weather(o) for o in observations]
    frozen = np.array([w.snow for w in weather])
    return dict(
        wind=np.array([max(number(o["gust_kt"]), number(o["wind_kt"])) for o in observations]),
        rain=np.array([0 if frozen[i] else rain_class(o) for i, o in enumerate(observations)], float),
        snow=np.array([snow_class(o) if frozen[i] else 0 for i, o in enumerate(observations)], float),
        cloud=np.array([SKY_CATEGORY.get(o["sky_cover"], np.nan) for o in observations]),
        thunder=np.array([float(w.thunder) for w in weather]),
    )


def bucket_boundaries(times, starts, variant):
    """For each row start time (seconds), the index in times where each bucket begins, and where the last one ends"""
    edges = [0] + [bucket[1] for bucket in BUCKETS[variant]]
    first = np.searchsorted(times, starts, side="left")
    rest = [np.searchsorted(times, starts + hours * 3600, side="right") for hours in edges[1:]]
    return np.column_stack([first] + rest)


def bucket_values(values, boundaries, component):
    """The peak (or most common sky cover) of values in each bucket of each row, and whether the bucket has a report"""
    count = boundaries.shape[1] - 1
    result = np.zeros((len(boundaries), count))
    known = np.zeros((len(boundaries), count), bool)
    if component == "cloud":
        cumulative = [np.concatenate([[0.0], np.cumsum(values == category)]) for category in range(5)]
    else:
        padded = np.append(np.nan_to_num(values, nan=0.0), 0.0)
    for k in range(count):
        start, end = boundaries[:, k], boundaries[:, k + 1]
        if component == "cloud":
            counts = np.column_stack([c[end] - c[start] for c in cumulative])
            known[:, k] = counts.sum(1) > 0
            result[:, k] = counts.shape[1] - 1 - np.argmax(counts[:, ::-1], axis=1)
        else:
            known[:, k] = end > start
            interleaved = np.empty(2 * len(start), int)
            interleaved[0::2], interleaved[1::2] = np.minimum(start, len(values)), np.minimum(end, len(values))
            peaks = np.maximum.reduceat(padded, interleaved)[0::2]
            result[:, k] = np.where(known[:, k], peaks, 0.0)
    return result, known


def row_targets(rows, variant):
    """
    For each component, the bin of each row in each bucket, shape (rows, buckets), and where it is known. Rows must
    have 'station' and 't' (as the rows of features.load_rows do).
    """
    count = len(BUCKETS[variant])
    bins = {c: np.zeros((len(rows), count), int) for c in COMPONENTS}
    known = {c: np.zeros((len(rows), count), bool) for c in COMPONENTS}
    by_station = {}
    for i, r in enumerate(rows):
        by_station.setdefault(r["station"], []).append(i)
    for station, indices in by_station.items():
        observations = weather_stations.load_observations(station)
        times = np.array([datetime.fromisoformat(o["time"].replace("Z", "+00:00")).timestamp() for o in observations])
        values = observation_values(observations)
        starts = np.array([rows[i]["t"].timestamp() for i in indices])
        boundaries = bucket_boundaries(times, starts, variant)
        for component in COMPONENTS:
            amount, seen = bucket_values(values[component], boundaries, component)
            bins[component][indices] = np.searchsorted(EDGES[component], amount, side="right")
            known[component][indices] = seen
    return bins, known


def label_matrix(bins, known, variant):
    """The one-hot explicit-bin labels and known mask in the order of output_names(variant)"""
    columns, masks = [], []
    for k, bucket in enumerate(BUCKETS[variant]):
        for component in COMPONENTS:
            for b in range(1, BINS[component]):
                columns.append(bins[component][:, k] == b)
                masks.append(known[component][:, k])
    return np.column_stack(columns).astype(float), np.column_stack(masks)


def output_columns(variant):
    """{(component, bucket index): the output indices of its bins 1 up}"""
    columns, position = {}, 0
    for k, _ in enumerate(BUCKETS[variant]):
        for component in COMPONENTS:
            columns[(component, k)] = list(range(position, position + BINS[component] - 1))
            position += BINS[component] - 1
    return columns


def at_least(probability, columns, component, bucket, b):
    """The chance of bin b or higher for a component in a bucket"""
    return probability[:, columns[(component, bucket)][b - 1:]].sum(1)
