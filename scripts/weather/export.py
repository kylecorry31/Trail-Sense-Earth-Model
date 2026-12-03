"""
Writes the weather model as the asset files Trail Sense loads, one per network, and a golden file of inputs and the
chances the app must compute from them for its test.

Each asset file is little-endian:
- "TSWN", the format version (int32), the number of inputs, the number of layers, then for each layer its number of
  outputs (int32 each)
- the softmax groups: their count, then for each its size and output indices (int32)
- each layer's weights (outputs x inputs, row by row) and biases (float32), with the standardization of the inputs
  folded into the first layer, so the network takes the raw inputs in the order of scripts/weather/network.py
  BASE_FEATURES; hidden layers are ReLU and the output layer is a sigmoid for each output outside a softmax group
- the displayed chances: their count, then for each its name (int32 length and UTF-8), the outputs it adds up
  (count and indices), the number of calibration maps without a logged sky (1 for every location, or 4 for the
  latitude bands below 23.5, 23.5 to 35, 35 to 55 and 55 degrees or more), then each map and the map for a logged sky,
  each as KNOTS chances followed by KNOTS calibrated chances (between knots the map is linear, beyond them flat), and
  the low, medium and high sensitivity thresholds of the calibrated chance (NaN where the app doesn't compare it to one)
"""
import csv
import os
import struct

import numpy as np

from scripts.weather import evaluation, network as wn, outputs as wo
from scripts.weather.calibration import KNOTS, apply_map
from scripts.weather.fit import BUCKETS

VERSION = 1
BANDS = [name for name, _, _ in wo.LATITUDE_BANDS]
SENSITIVE = ("wet", "wind", "thunder", "storm")
NETWORKS = {
    "precipitation": [(kind, bucket, 0) for kind in ("wet", "snow") for bucket in BUCKETS],
    "wind": [("wind", bucket, b) for bucket in BUCKETS[:2] for b in (1, 2, 3)],
    "cloud": [("cloud", bucket, b) for bucket in BUCKETS for b in (1, 2, 3)],
    "thunder": [("thunder", bucket, 0) for bucket in ((0, 3), (3, 12))],
    "storm": [("storm", bucket, 0) for bucket in ((0, 3), (3, 12))],
}
STORM_ALERT = ("storm", (0, 3), 0)


def label_of(spec):
    kind, bucket, b = spec
    return f"{kind} {bucket[0]}-{bucket[1]}h at least bin {b}" if b else wo.output_name(kind, bucket)


def kept_outputs(specs, displayed):
    """The network outputs the displayed chances need: all of a softmax group, or the sigmoid outputs they use"""
    return [j for j, s in enumerate(specs) if s[2] or s in displayed]


def columns_of(specs, kept, spec):
    kind, bucket, b = spec
    return [kept.index(j) for j, s in enumerate(specs) if s[0] == kind and s[1] == bucket and s[2] >= b and j in kept]


def calibrated(entry, chance, bands, sky):
    """chance with the map for its latitude band (bands: {band: rows}) or, where sky, the logged-sky map"""
    result = np.empty_like(chance)
    for name, rows in bands.items():
        knots = entry["maps"][name] if entry["kind"] == "band" else entry["maps"]["all"]
        result[rows] = apply_map(knots, chance[rows])
    result[sky] = apply_map(entry["sky"], chance[sky])
    return result


def thresholds(spec, held, calibration, beta=None):
    """(low, medium, high) for the calibrated chance of spec on the held out stations, or NaN where not compared"""
    kind = spec[0]
    if kind == "cloud":
        return (np.nan,) * 3
    data = held["site"]
    observed, valid, chance = data["chances"][label_of(spec)]
    chance = calibrated(calibration[label_of(spec)], chance.astype(float), data["bands"],
                        np.zeros(len(chance), bool))[valid]
    observed = observed[valid]
    medium = evaluation.best_f_beta_threshold(chance, observed, beta) if beta else \
        evaluation.best_threshold(chance, observed)
    if kind not in SENSITIVE:
        return medium, medium, medium
    share = (chance >= medium).mean()
    return (evaluation.threshold_for_share(chance, share * wn.SENSITIVITY_RATES["low"]), medium,
            evaluation.threshold_for_share(chance, share * wn.SENSITIVITY_RATES["high"]))


def sliced(network, kept):
    weights, bias = network.layers[-1]
    return wn.Network(network.mean, network.scale, network.layers[:-1] + [(weights[:, kept], bias[kept])])


def exported_networks(model, held):
    """
    {name: (network, softmax groups, displayed)}, the networks as the app reads them, with displayed as
    [(name, columns, calibration entry, (low, medium, high))]
    """
    exported = {}
    for name, displayed_specs in NETWORKS.items():
        specs = model["groups"][name]["specs"]
        kept = kept_outputs(specs, displayed_specs)
        groups = [[kept.index(specs.index(s)) for s in specs if (s[0], s[1]) == key and s[2]]
                  for key in dict.fromkeys((s[0], s[1]) for s in specs if s[2])]
        network = sliced(model["groups"][name]["network"], kept).pruned()
        displayed = [(wo.output_name(*s), columns_of(specs, kept, s), model["calibration"][label_of(s)],
                      thresholds(s, held, model["calibration"])) for s in displayed_specs]
        if name == "storm":
            displayed.append(("storm_alert", columns_of(specs, kept, STORM_ALERT),
                              model["calibration"][label_of(STORM_ALERT)],
                              thresholds(STORM_ALERT, held, model["calibration"], evaluation.STORM_ALERT_BETA)))
        exported[name] = (network, groups, displayed)
    return exported


def write_map(file, knots):
    centers, rates = knots
    file.write(struct.pack(f"<{KNOTS}f", *centers))
    file.write(struct.pack(f"<{KNOTS}f", *rates))


def write_network(path, network, groups, displayed):
    layers = network.raw_layers()
    with open(path, "wb") as file:
        file.write(b"TSWN")
        file.write(struct.pack("<3i", VERSION, layers[0][0].shape[0], len(layers)))
        file.write(struct.pack(f"<{len(layers)}i", *[len(bias) for _, bias in layers]))
        file.write(struct.pack("<i", len(groups)))
        for group in groups:
            file.write(struct.pack(f"<{len(group) + 1}i", len(group), *group))
        for weights, bias in layers:
            file.write(weights.T.astype("<f4").tobytes())
            file.write(bias.astype("<f4").tobytes())
        file.write(struct.pack("<i", len(displayed)))
        for name, columns, entry, levels in displayed:
            encoded = name.encode()
            file.write(struct.pack(f"<i{len(encoded)}s", len(encoded), encoded))
            file.write(struct.pack(f"<{len(columns) + 1}i", len(columns), *columns))
            maps = [entry["maps"][band] for band in BANDS] if entry["kind"] == "band" else [entry["maps"]["all"]]
            file.write(struct.pack("<i", len(maps)))
            for knots in maps + [entry["sky"]]:
                write_map(file, knots)
            file.write(struct.pack("<3f", *levels))


def export(model, held, directory):
    os.makedirs(directory, exist_ok=True)
    for name, (network, groups, displayed) in exported_networks(model, held).items():
        path = os.path.join(directory, f"{name}.bin")
        write_network(path, network, groups, displayed)
        print(f"  {name}: hidden {[len(b) for _, b in network.layers[:-1]]}, {os.path.getsize(path) / 1000:.1f} KB, "
              + ", ".join(f"{n} {levels[1]:.3f}" for n, _, _, levels in displayed), flush=True)
    print(f"total {sum(os.path.getsize(os.path.join(directory, f)) for f in os.listdir(directory)) / 1000:.1f} KB")


def write_golden(model, held, path):
    """A few inputs (with and without pressure and a logged sky, at several latitudes) and every displayed chance"""
    exported = exported_networks(model, held)
    features = model["features"]
    rng = np.random.default_rng(0)
    rows = []
    for latitude, sky, pressure in ((45.0, False, True), (10.0, False, True), (60.0, True, True), (30.0, True, False)):
        x = np.zeros(len(features))
        x[features.index("pressure_from_standard")] = -8.0 if pressure else 0
        x[features.index("has_pressure")] = 1.0 if pressure else 0
        x[features.index("pressure_history_hours")] = 48.0 if pressure else 0
        for h in wn.DIFFERENCE_HOURS:
            x[features.index(f"pressure_difference_{h}h")] = -min(h, 6) * rng.uniform(0.3, 1.5) if pressure else 0
        x[features.index("solar_hour_sine")], x[features.index("solar_hour_cosine")] = np.sin(1.0), np.cos(1.0)
        x[features.index("season_sine")], x[features.index("season_cosine")] = np.sin(2.0), np.cos(2.0)
        x[features.index("low_temperature")], x[features.index("high_temperature")] = 4.0, 14.0
        x[features.index("log_monthly_precipitation")] = np.log1p(80.0)
        x[features.index("prevailing_wind_east")], x[features.index("prevailing_wind_north")] = 2.0, -1.0
        x[features.index("cloud_cover")] = 0.6
        if sky:
            x[features.index("recent_cumulonimbus")] = 1.0
            x[features.index("earlier_altostratus")] = 1.0
        rows.append((latitude, sky, x))
    names = [n for _, (_, _, displayed) in exported.items() for n, _, _, _ in displayed]
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", newline="") as file:
        writer = csv.writer(file, lineterminator="\n")
        writer.writerow(["latitude", "sky_logged"] + features + names)
        for latitude, sky, x in rows:
            band = next(name for name, low, high in wo.LATITUDE_BANDS if low <= abs(latitude) < high)
            values = []
            for name, (network, groups, displayed) in exported.items():
                wn.use_outputs([str(i) for i in range(len(network.layers[-1][1]))],
                               [[str(i) for i in g] for g in groups])
                probability = network.predict(x[None, :])[0]
                for _, columns, entry, _ in displayed:
                    raw = probability[columns].sum()
                    knots = entry["sky"] if sky else entry["maps"][band if entry["kind"] == "band" else "all"]
                    values.append(float(apply_map(knots, np.array([raw]))[0]))
            writer.writerow([f"{latitude:g}", int(sky)] + [f"{v:.7g}" for v in x] + [f"{v:.7g}" for v in values])
