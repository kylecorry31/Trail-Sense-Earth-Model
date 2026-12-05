"""
Scores of the weather network held out by site (5 folds): station mean HSS with thresholds picked on the other folds,
and median station Brier skill against the station's own rate. Seed noise is about 0.01 HSS.
"""
import json
import os

import numpy as np

from scripts.weather.network import (
    CONDITIONS, DERIVED, EVENTS, FOLDS, FORECASTS, SENSITIVE_FORECASTS, SENSITIVITIES, SENSITIVITY_RATES, SKIES, derive,
)

STORM_ALERT_BETA = 0.5
STORM_ALERT_OUTPUT = "storm_next_3h"
CASE_STATIONS = ["PVD", "BOS", "BDL", "ORH", "ALB", "PWM", "BUF", "ERI", "SYR", "GRR", "MKE", "CLE", "CYYZ", "RJSN",
                 "RJSS", "RJCC", "ENBR", "ENGM", "SLC", "DEN"]
PROBE_CONDITIONS = ("precipitation_next_3h", "precipitation_next_12h", "overcast_next_3h", "clear_next_3h",
                    "snow_next_12h", "wind_next_3h")


def hss(predicted, observed):
    a = np.sum(predicted & observed)
    b = np.sum(predicted & ~observed)
    c = np.sum(~predicted & observed)
    d = np.sum(~predicted & ~observed)
    n = a + b + c + d
    expected = ((a + c) * (a + b) + (c + d) * (b + d)) / n
    return (a + d - expected) / (n - expected) if n != expected else 0.0


def brier_skill_score(probability, observed):
    rate = observed.mean()
    reference = rate * (1 - rate)
    return 1 - np.mean((probability - observed) ** 2) / reference if reference > 0 else 0.0


def best_threshold(probability, observed):
    order = np.argsort(-probability)
    sorted_observed = observed[order]
    n = len(observed)
    positives = sorted_observed.sum()
    a = np.cumsum(sorted_observed)
    b = np.arange(1, n + 1) - a
    c = positives - a
    d = n - positives - b
    expected = ((a + c) * (a + b) + (c + d) * (b + d)) / n
    return probability[order][int(np.argmax((a + d - expected) / np.maximum(n - expected, 1e-9)))]


def best_f_beta_threshold(probability, observed, beta):
    order = np.argsort(-probability)
    hits = np.cumsum(observed[order])
    precision = hits / np.arange(1, len(observed) + 1)
    recall = hits / max(observed.sum(), 1)
    f = (1 + beta ** 2) * precision * recall / np.maximum(beta ** 2 * precision + recall, 1e-9)
    return probability[order][int(np.argmax(f))]


def threshold_for_share(probability, share):
    """The threshold that forecasts the given share of the samples"""
    return np.quantile(probability, 1 - min(share, 1))


def forecast_chance(probability, name):
    """The chance of a DERIVED output"""
    return probability[:, DERIVED.index(name)]


def forecast_label(Y, known, name):
    """Whether a DERIVED output happened, and where that is known"""
    j = DERIVED.index(name)
    return Y[:, j] > 0, known[:, j]


def best_thresholds(probability, Y, known):
    """Thresholds that maximize HSS"""
    thresholds = {}
    for name in FORECASTS:
        j = DERIVED.index(name)
        thresholds[name] = best_threshold(probability[known[:, j], j], Y[known[:, j], j] > 0)
    return thresholds


def sensitivity_thresholds(probability, known, medium):
    """For each sensitivity, thresholds that forecast each sensitive output its rate times as often as Medium"""
    medium_forecast = forecast(probability, medium)
    levels = {"medium": medium}
    for level, rate in SENSITIVITY_RATES.items():
        thresholds = dict(medium)
        for name in SENSITIVE_FORECASTS:
            j = DERIVED.index(name)
            share = medium_forecast[known[:, j], j].mean() * rate
            thresholds[name] = threshold_for_share(probability[known[:, j], j], share)
        levels[level] = thresholds
    return levels


def forecast(probability, thresholds):
    """What the app shows for each DERIVED output: an output at its threshold, and the likeliest sky of clear, overcast
    and neither"""
    predicted = np.zeros(probability.shape, bool)
    for name in FORECASTS:
        predicted[:, DERIVED.index(name)] = probability[:, DERIVED.index(name)] >= thresholds[name]
    for clear, overcast in SKIES:
        c, o = DERIVED.index(clear), DERIVED.index(overcast)
        likeliest = np.argmax(np.column_stack([1 - probability[:, c] - probability[:, o], probability[:, c],
                                               probability[:, o]]), 1)
        predicted[:, c] = likeliest == 1
        predicted[:, o] = likeliest == 2
    return predicted


def forecast_shown(predicted, name):
    event = name.removesuffix("_next_12h")
    if event in EVENTS:
        return predicted[:, DERIVED.index(f"{event}_next_3h")] | predicted[:, DERIVED.index(f"{event}_3h_to_12h")]
    return predicted[:, DERIVED.index(name)]


def storm_chance(probability):
    return forecast_chance(probability, STORM_ALERT_OUTPUT)


def storm_happened(Y):
    return Y[:, DERIVED.index(STORM_ALERT_OUTPUT)] > 0


def storm_alert_thresholds(probability, Y):
    chance = storm_chance(probability)
    medium = best_f_beta_threshold(chance, storm_happened(Y), STORM_ALERT_BETA)
    medium_share = (chance >= medium).mean()
    levels = {"medium": medium}
    for level, rate in SENSITIVITY_RATES.items():
        levels[level] = threshold_for_share(chance, medium_share * rate)
    return levels


def held_out_predictions(fold_networks, X, fold):
    """The DERIVED chances from the networks that didn't train on each sample's fold"""
    probability = np.zeros((len(X), len(CONDITIONS)))
    for k, fold_network in enumerate(fold_networks):
        probability[fold == k] = fold_network.predict(X[fold == k])
    return derive(probability)


def reported_conditions():
    """The DERIVED outputs the app forecasts on their own, without an event's next 12 hours"""
    return [(j, c) for j, c in enumerate(DERIVED) if not c.endswith("_next_12h") or c.removesuffix("_next_12h") not in EVENTS]


def report(name, held_out, Y, known, fold, stations):
    predicted = np.zeros(Y.shape, bool)
    for k in range(FOLDS):
        other = fold != k
        predicted[fold == k] = forecast(held_out[fold == k], best_thresholds(held_out[other], Y[other], known[other]))
    print(name, flush=True)
    evaluated = lambda valid: [valid & (stations == s) for s in sorted(set(stations)) if (valid & (stations == s)).sum() > 100]
    for j, condition in reported_conditions():
        valid, observed = known[:, j], Y[:, j] > 0
        station_hss = [hss(predicted[m, j], observed[m]) for m in evaluated(valid)]
        station_bss = [brier_skill_score(held_out[m, j], observed[m]) for m in evaluated(valid)]
        print(f"  {condition}: held out station mean HSS {np.mean(station_hss):.3f}, pooled "
              f"{hss(predicted[valid, j], observed[valid]):.3f}; station median Brier skill "
              f"{np.median(station_bss):.3f}", flush=True)
    for event in EVENTS:
        observed, valid = forecast_label(Y, known, f"{event}_next_12h")
        shown = forecast_shown(predicted, f"{event}_next_12h")
        chance = forecast_chance(held_out, f"{event}_next_12h")
        print(f"  {event}_next_12h: held out station mean HSS "
              f"{np.mean([hss(shown[m], observed[m]) for m in evaluated(valid)]):.3f}, pooled "
              f"{hss(shown[valid], observed[valid]):.3f}; station median Brier skill "
              f"{np.median([brier_skill_score(chance[m], observed[m]) for m in evaluated(valid)]):.3f}", flush=True)


def report_with_thresholds(name, probability, held_out, Y, known, fold, rows):
    """Pooled scores of probability on rows, forecast with the thresholds the app uses, which are chosen on the held
    out forecasts with pressure of the other folds"""
    predicted = np.zeros((rows.sum(), len(DERIVED)), bool)
    row_fold = fold[rows]
    for k in range(FOLDS):
        other = fold != k
        predicted[row_fold == k] = forecast(probability[row_fold == k],
                                            best_thresholds(held_out[other], Y[other], known[other]))
    print(name, flush=True)
    for j, condition in reported_conditions():
        valid = known[rows, j]
        observed = Y[rows, j][valid] > 0
        hits = (predicted[valid, j] & observed).sum()
        print(f"  {condition}: pooled HSS {hss(predicted[valid, j], observed):.3f}, POD "
              f"{hits / max(observed.sum(), 1):.2f}, FAR {1 - hits / max(predicted[valid, j].sum(), 1):.2f}", flush=True)


def report_sensitivity(held_out, Y, known, fold):
    """Each sensitivity's forecasts and storm alerts, with thresholds picked without the reported fold"""
    print("Sensitivity (share of forecasts showing it, POD, FAR)", flush=True)
    predicted = {level: np.zeros(Y.shape, bool) for level in SENSITIVITIES}
    alerted = {level: np.zeros(len(Y), bool) for level in SENSITIVITIES}
    for k in range(FOLDS):
        other = fold != k
        medium = best_thresholds(held_out[other], Y[other], known[other])
        thresholds = sensitivity_thresholds(held_out[other], known[other], medium)
        alert_thresholds = storm_alert_thresholds(held_out[other], Y[other])
        for level in SENSITIVITIES:
            predicted[level][fold == k] = forecast(held_out[fold == k], thresholds[level])
            alerted[level][fold == k] = storm_chance(held_out[fold == k]) >= alert_thresholds[level]

    def scores(forecasted, observed):
        hits = np.sum(forecasted & observed)
        return (f"{forecasted.mean():.3f}, POD {hits / max(observed.sum(), 1):.2f}, "
                f"FAR {1 - hits / max(forecasted.sum(), 1):.2f}")

    for name in SENSITIVE_FORECASTS:
        observed, valid = forecast_label(Y, known, name)
        print(f"  {name}: " + "; ".join(
            f"{level} {scores(forecast_shown(predicted[level], name)[valid], observed[valid])}"
            for level in SENSITIVITIES), flush=True)
    print("  storm alert: " + "; ".join(
        f"{level} {scores(alerted[level], storm_happened(Y))}" for level in SENSITIVITIES))


def report_snow_rule(rows, Y, known):
    """The rule the network replaced: snow when the climate's mean daily temperature is at or below freezing"""
    mean_temperature = np.array([(r["low"] + r["high"]) / 2 for r in rows])
    for condition in ("snow_next_12h", "snow_12h_to_24h"):
        j = DERIVED.index(condition)
        valid = known[:, j]
        print(f"  {condition} freezing rule: pooled HSS {hss(mean_temperature[valid] <= 0, Y[valid, j] > 0):.3f}")


def report_cases(held_out, Y, known, rows, X, options):
    """Held out chance against what happened after a cold season pressure rise, at stations whose geography differs"""
    print("Cold season rise (3h >= 1.5 hPa, 24h >= 8 hPa, mean of high <= 10 C): held out chance / observed rate", flush=True)
    features = options.features
    stations = np.array([r["station"] for r in rows])
    rising = (X[:, features.index("pressure_difference_3h")] >= 1.5) & (X[:, features.index("pressure_difference_24h")] >= 8) \
             & (np.array([r["high"] for r in rows]) <= 10)
    for station in CASE_STATIONS:
        mask = rising & (stations == station)
        if mask.sum() < 5:
            continue
        parts = []
        for condition in ("precipitation_next_3h", "overcast_next_3h", "snow_next_12h"):
            j = DERIVED.index(condition)
            valid = mask & known[:, j]
            if valid.sum():
                parts.append(f"{condition} {held_out[valid, j].mean():.2f}/{Y[valid, j].mean():.2f}")
        print(f"  {station} (n={mask.sum()}): " + ", ".join(parts), flush=True)


def probe(network, options):
    """The network's chances for the inputs in WEATHER_PROBE, a JSON object of named feature maps"""
    path = os.environ.get("WEATHER_PROBE")
    if not path:
        return
    features = options.features
    for name, values in json.load(open(path)).items():
        chance = derive(network.predict(np.array([[values.get(n, 0.0) for n in features]])))[0]
        print(f"Probe {name}: " + ", ".join(f"{c} {chance[j]:.2f}" for j, c in enumerate(DERIVED)
                                            if c in PROBE_CONDITIONS), flush=True)


def report_dead_units(network, X):
    values = (X - network.mean) / network.scale
    for layer, (weights, bias) in enumerate(network.layers[:-1]):
        values = np.maximum(values @ weights + bias, 0)
        active = (values > 0).mean(0)
        print(f"  hidden layer {layer + 1}: {np.sum(active < 0.01)} of {len(active)} units active on under 1% of samples")
