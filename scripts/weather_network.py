"""
The weather forecast network: its inputs and outputs, training, and the Kotlin file (WeatherNetworkCoefficients.kt) the
app reads it from.

Outputs: precipitation, storm and wind in only the next 3 hours, in both the next 3 hours and 3 to 12 hours, or in
only 3 to 12 hours, thunderstorm in 12 hours, precipitation in 12 to 24 hours, clear or overcast sky in the next 3 hours
and in 12 to 24 hours, and whether the precipitation is mostly snow. Outputs that can't happen together share a softmax
with a "none" case; the rest are sigmoids.
"""
import csv
import math
import os
import re
from dataclasses import dataclass

import numpy as np


LOGGED_SKY_WINDOWS = {"recent": (0, 1), "earlier": (1, 4)}
CLOUD_TYPES = ("Cirrus", "Cirrocumulus", "Cirrostratus", "Altocumulus", "Altostratus", "Nimbostratus", "Stratocumulus",
               "Stratus", "Cumulus", "Cumulonimbus")
DIFFERENCE_HOURS = [1, 2, 3, 4, 6, 8, 10, 12, 15, 18, 21, 24, 30, 36, 42, 48]
DIFFERENCES = [f"pressure_difference_{h}h" for h in DIFFERENCE_HOURS]
BASE_FEATURES = ["pressure_from_standard"] + DIFFERENCES + ["has_pressure", "pressure_history_hours"] + [
    "solar_hour_sine", "solar_hour_cosine", "season_sine", "season_cosine", "absolute_latitude",
    "low_temperature", "high_temperature", "log_monthly_precipitation", "log_annual_precipitation",
    "prevailing_wind_east", "prevailing_wind_north", "cloud_cover"] + [
    f"{window}_{name}" for window in LOGGED_SKY_WINDOWS
    for name in ["clear"] + [name.lower() for name in CLOUD_TYPES]]

EVENTS = ("precipitation", "storm", "wind")
EVENT_WINDOWS = ("next_3h_only", "next_3h_and_3h_to_12h", "3h_to_12h_only")
OTHER_CONDITIONS = [
    "clear_next_3h", "overcast_next_3h", "thunderstorm_next_12h", "precipitation_12h_to_24h", "clear_12h_to_24h",
    "overcast_12h_to_24h", "snow_next_12h", "snow_12h_to_24h"]
CONDITIONS = [f"{name}_{window}" for window in EVENT_WINDOWS for name in EVENTS] + OTHER_CONDITIONS
# Each group is a softmax over its outputs and the implicit case where none of them happen
SOFTMAX_GROUPS = [[f"{name}_{window}" for window in EVENT_WINDOWS] for name in EVENTS] + [
    ["clear_next_3h", "overcast_next_3h"], ["clear_12h_to_24h", "overcast_12h_to_24h"]]
EVENT_WINDOW_PARTS = {"next_3h": ("next_3h_only", "next_3h_and_3h_to_12h"),
                      "3h_to_12h": ("next_3h_and_3h_to_12h", "3h_to_12h_only"),
                      "next_12h": EVENT_WINDOWS}
DERIVED = [f"{name}_{window}" for window in EVENT_WINDOW_PARTS for name in EVENTS] + OTHER_CONDITIONS
GROUP_COLUMNS = [[CONDITIONS.index(c) for c in group] for group in SOFTMAX_GROUPS]
SIGMOID_COLUMNS = [j for j in range(len(CONDITIONS)) if not any(j in group for group in GROUP_COLUMNS)]
# The outputs the app compares to a threshold; the sky is the likeliest of clear, overcast and neither instead
FORECASTS = [f"{name}_{window}" for window in ("next_3h", "3h_to_12h") for name in EVENTS] + [
    "thunderstorm_next_12h", "precipitation_12h_to_24h", "snow_next_12h", "snow_12h_to_24h"]
SKIES = [("clear_next_3h", "overcast_next_3h"), ("clear_12h_to_24h", "overcast_12h_to_24h")]
SENSITIVITY_RATES = {"low": 2 / 3, "high": 1.5}
SENSITIVE_FORECASTS = FORECASTS[:-2]
SENSITIVITIES = ("low", "medium", "high")

L2_PENALTY = 1e-3
PRUNE_WEIGHT = 1e-4
EPOCHS = 60
BATCH_SIZE = 512
LEARNING_RATE = 3e-3
FOLDS = 5


def longitude_fold(longitude):
    """The fold of the 72 degree band of longitude, starting at -180, that the longitude is in"""
    return int((longitude + 180) % 360 // (360 / FOLDS))


@dataclass(frozen=True)
class Options:
    """
    The experiment options, from the environment by default: WEATHER_FOLDS (longitude to hold out 72 degree bands of
    longitude, by default random sites), WEATHER_HIDDEN_LAYERS (ex. 32,32) and WEATHER_SEED. To test the code on a small run: WEATHER_EPOCHS, WEATHER_STATIONS (a list of station ids) and
    WEATHER_PROCESSES (the number of training processes, by default one per core).
    """
    fold_by: str = "site"
    hidden_layers: tuple = (32, 32)
    seed: int = 0
    epochs: int = EPOCHS
    stations: tuple = ()
    processes: int = None

    @staticmethod
    def from_environment():
        return Options(
            "longitude" if os.environ.get("WEATHER_FOLDS") == "longitude" else "site",
            tuple(int(n) for n in os.environ.get("WEATHER_HIDDEN_LAYERS", "32,32").split(",")),
            int(os.environ.get("WEATHER_SEED", "0")),
            int(os.environ.get("WEATHER_EPOCHS", str(EPOCHS))),
            tuple(filter(None, os.environ.get("WEATHER_STATIONS", "").split(","))),
            int(os.environ["WEATHER_PROCESSES"]) if "WEATHER_PROCESSES" in os.environ else None,
        )

    @property
    def features(self):
        return BASE_FEATURES


def derive(values, known=None):
    """The outputs in DERIVED order, summing an event's outputs for each window. Labels sum the same way because an
    event's outputs can't both happen. With known, a window is known where all of its outputs are."""
    columns, known_columns = [], []
    for name in DERIVED:
        event, _, window = name.partition("_")
        parts = [CONDITIONS.index(f"{event}_{part}") for part in EVENT_WINDOW_PARTS[window]] \
            if event in EVENTS and window in EVENT_WINDOW_PARTS else [CONDITIONS.index(name)]
        columns.append(values[:, parts].sum(1))
        if known is not None:
            known_columns.append(known[:, parts].all(1))
    derived = np.column_stack(columns)
    return derived if known is None else (derived, np.column_stack(known_columns))


def activate(logits):
    """A sigmoid for each output outside SOFTMAX_GROUPS and a softmax over each group, matching WeatherNetwork.kt"""
    probability = np.empty_like(logits)
    probability[:, SIGMOID_COLUMNS] = 1 / (1 + np.exp(-logits[:, SIGMOID_COLUMNS]))
    for group in GROUP_COLUMNS:
        values = np.concatenate([np.zeros((len(logits), 1), logits.dtype), logits[:, group]], 1)
        values = np.exp(values - values.max(1, keepdims=True))
        probability[:, group] = (values / values.sum(1, keepdims=True))[:, 1:]
    return probability


class Network:
    """ReLU hidden layers and a linear output layer, matching Sol's NeuralNetwork relu and linear layers, then the
    activation of each output"""

    def __init__(self, mean, scale, layers):
        self.mean, self.scale, self.layers = mean, scale, layers

    def predict(self, X):
        values = (X - self.mean) / self.scale
        for weights, bias in self.layers[:-1]:
            values = np.maximum(values @ weights + bias, 0)
        weights, bias = self.layers[-1]
        return activate(values @ weights + bias)

    def pruned(self):
        """The network without the hidden units L2 shrank to nothing, so the app doesn't compute them"""
        layers = list(self.layers)
        for i in range(len(layers) - 1, 0, -1):
            weights, bias = layers[i]
            kept = np.abs(weights).max(1) > PRUNE_WEIGHT
            layers[i] = (weights[kept], bias)
            previous_weights, previous_bias = layers[i - 1]
            layers[i - 1] = (previous_weights[:, kept], previous_bias[kept])
        return Network(self.mean, self.scale, layers)

    def raw_layers(self):
        """The layers with the standardization folded into the first layer, so the network takes raw inputs"""
        weights, bias = self.layers[0]
        first = (weights / self.scale[:, None], bias - (self.mean / self.scale) @ weights)
        return [first] + self.layers[1:]


def train(X, Y, known, options, seed=None):
    """Adam on the cross entropy of the known labels, with He initialization for the ReLU layers. A softmax group's
    cross entropy has the same gradient as a sigmoid's, the probability minus the label, so only the activation differs.
    A group is known only where all its labels are."""
    rng = np.random.default_rng(options.seed if seed is None else seed)
    mean, scale = X.mean(0), X.std(0) + 1e-9
    Z = (X - mean) / scale
    known = known.copy()
    for group in GROUP_COLUMNS:
        known[:, group] = known[:, group].min(1, keepdims=True)
    rate = np.clip((Y * known).sum(0) / np.maximum(known.sum(0), 1), 1e-3, 1 - 1e-3)
    initial_bias = np.log(rate / (1 - rate))
    for group in GROUP_COLUMNS:
        initial_bias[group] = np.log(rate[group] / np.clip(1 - rate[group].sum(), 1e-3, 1))
    sizes = [Z.shape[1]] + list(options.hidden_layers)
    params = []
    for inputs, outputs in zip(sizes, sizes[1:]):
        params += [rng.normal(0, math.sqrt(2 / inputs), (inputs, outputs)), np.zeros(outputs)]
    params += [rng.normal(0, math.sqrt(1 / sizes[-1]), (sizes[-1], Y.shape[1])), initial_bias]
    first_moment = [np.zeros_like(p) for p in params]
    second_moment = [np.zeros_like(p) for p in params]
    step = 0
    for _ in range(options.epochs):
        order = rng.permutation(len(Z))
        for start in range(0, len(Z), BATCH_SIZE):
            batch = order[start:start + BATCH_SIZE]
            activations, pre_activations = [Z[batch]], []
            for i in range(0, len(params) - 2, 2):
                pre_activations.append(activations[-1] @ params[i] + params[i + 1])
                activations.append(np.maximum(pre_activations[-1], 0))
            probability = activate(activations[-1] @ params[-2] + params[-1])
            delta = (probability - Y[batch]) * known[batch] / max(known[batch].sum(), 1)
            gradients = [None] * len(params)
            for layer in range(len(params) // 2 - 1, -1, -1):
                weights = params[2 * layer]
                gradients[2 * layer] = activations[layer].T @ delta + L2_PENALTY * weights
                gradients[2 * layer + 1] = delta.sum(0)
                if layer > 0:
                    delta = (delta @ weights.T) * (pre_activations[layer - 1] > 0)
            step += 1
            for i, gradient in enumerate(gradients):
                first_moment[i] = 0.9 * first_moment[i] + 0.1 * gradient
                second_moment[i] = 0.999 * second_moment[i] + 0.001 * gradient ** 2
                params[i] -= LEARNING_RATE * (first_moment[i] / (1 - 0.9 ** step)) / (
                        np.sqrt(second_moment[i] / (1 - 0.999 ** step)) + 1e-8)
    return Network(mean, scale, [(params[i], params[i + 1]) for i in range(0, len(params), 2)])


def train_fold(args):
    X, Y, known, train_mask, options = args
    return train(X[train_mask], Y[train_mask], known[train_mask], options)


def camel_case(name, capitalize=False):
    words = name.split("_")
    head = words[0].capitalize() if capitalize else words[0]
    return head + "".join(word.capitalize() for word in words[1:])


def kotlin_floats(values):
    return "floatArrayOf(" + ", ".join(f"{v:.7g}f" if np.float32(v) != 0 else "0f" for v in values) + ")"


def kotlin_matrix(rows, indent):
    return "Matrix.create(\n" + indent + "    arrayOf(\n" + ",\n".join(
        indent + "        " + kotlin_floats(row) for row in rows) + "\n" + indent + "    )\n" + indent + ")"


def kotlin_thresholds(levels, name=None):
    value = lambda level: levels[level] if name is None else levels[level][name]
    return f"SensitivityThresholds({value('low'):.7g}f, {value('medium'):.7g}f, {value('high'):.7g}f)"


def write_kotlin(path, network, features, thresholds, alert_thresholds):
    """
    Writes WeatherNetworkCoefficients.kt.
    :param thresholds: for each sensitivity, the threshold of each of FORECASTS
    :param alert_thresholds: the storm alert threshold of each sensitivity
    """
    hidden_layer_sizes = [len(bias) for _, bias in network.layers[:-1]]
    indent = "        "
    layer = lambda weights, bias: (f"    NeuralNetwork.LayerWeights(\n{indent}{kotlin_matrix(weights.T, indent)},\n"
                                   f"{indent}{kotlin_matrix(bias[:, None], indent)}\n    )")
    output = lambda name: "WeatherOutput." + camel_case(name, True)
    with open(path, "w") as f:
        f.write(f"""package com.kylecorry.trail_sense.tools.weather.domain.forecasting.model

import com.kylecorry.sol.math.algebra.Matrix
import com.kylecorry.sol.math.classifiers.NeuralNetwork

// WHY: Generated by Trail-Sense-Earth-Model's generate-weather-model.py, do not edit by hand
internal enum class WeatherOutput {{
{",\n".join(f"    {camel_case(c, True)}" for c in CONDITIONS)}
}}

internal enum class WeatherForecast(val thresholds: SensitivityThresholds) {{
{",\n".join(f"    {camel_case(name, True)}({kotlin_thresholds(thresholds, name)})" for name in FORECASTS)}
}}

internal object WeatherNetworkCoefficients {{
    val stormAlertThresholds = {kotlin_thresholds(alert_thresholds)}

    val softmaxGroups = listOf(
{",\n".join("        listOf(" + ", ".join(output(c) for c in group) + ")" for group in SOFTMAX_GROUPS)}
    )

    val hiddenLayerSizes = listOf({", ".join(str(n) for n in hidden_layer_sizes)})

    val features = listOf(
{",\n".join(f'        "{n}"' for n in features)}
    )

    val layers = listOf(
{",\n".join("    " + layer(w, b) for w, b in network.raw_layers())}
    )
}}
""")


def write_golden(path, network, X, options):
    """A few inputs and the probabilities the network gives, so a test can check the exported network"""
    rng = np.random.default_rng(options.seed)
    sample = X[rng.choice(len(X), 5, replace=False)]
    probability = network.predict(sample)
    with open(path, "w", newline="") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(options.features + CONDITIONS)
        for features, outputs in zip(sample, probability):
            writer.writerow([f"{v:.7g}" for v in features] + [f"{v:.7g}" for v in outputs])


class ExportedNetwork:
    """A network and thresholds read back from WeatherNetworkCoefficients.kt, which takes the raw features"""

    def __init__(self, features, layers, thresholds, alert_thresholds):
        self.features = features
        self.layers = layers
        self.thresholds = thresholds
        self.alert_thresholds = alert_thresholds

    def predict(self, X, dtype=np.float64):
        """The probability of each of CONDITIONS for each row of raw features in the order of self.features"""
        values = np.asarray(X, dtype)
        for weights, bias in self.layers[:-1]:
            values = np.maximum(values @ weights.astype(dtype) + bias.astype(dtype), 0)
        weights, bias = self.layers[-1]
        return activate(values @ weights.astype(dtype) + bias.astype(dtype))


def read_kotlin(path):
    text = open(path).read()
    camel_to_forecast = {camel_case(name, True): name for name in FORECASTS}

    def thresholds(source):
        low, medium, high = (float(v) for v in re.findall(r"([-\d.eE]+)f", source))
        return dict(low=low, medium=medium, high=high)

    forecast_block = text[text.index("enum class WeatherForecast"):text.index("internal object")]
    forecast_thresholds = {
        camel_to_forecast[name]: thresholds(args)
        for name, args in re.findall(r"^\s*(\w+)\(SensitivityThresholds\(([^)]*)\)\)", forecast_block, re.M)}
    alert = thresholds(re.search(r"stormAlertThresholds = SensitivityThresholds\(([^)]*)\)", text).group(1))
    features = re.findall(r'"(\w+)"', text[text.index("val features"):text.index("val layers")])
    outputs = re.findall(r"^[ ]+(\w+),?$", text[text.index("enum class WeatherOutput"):text.index("enum class WeatherForecast")],
                         re.M)
    if outputs != [camel_case(c, True) for c in CONDITIONS]:
        raise ValueError(f"{path} has outputs this code doesn't know: {outputs}")
    layers = []
    for chunk in text[text.index("val layers"):].split("NeuralNetwork.LayerWeights(")[1:]:
        _, weights, bias = chunk.split("Matrix.create(")
        matrix = lambda source: np.array([[float(v.strip().removesuffix("f")) for v in row.split(",")] for row in
                                          re.findall(r"floatArrayOf\(([^)]*)\)", source)], np.float32)
        layers.append((matrix(weights).T, matrix(bias)[:, 0]))
    if len(forecast_thresholds) != len(FORECASTS):
        raise ValueError(f"{path} is missing forecast thresholds")
    return ExportedNetwork(features, layers, forecast_thresholds, alert)
