"""
Fits the weather forecast network that Trail Sense uses (WeatherNetworkCoefficients.kt) to the observations of the
stations in source/weather (python download-weather-stations.py), with the local climate read from the temperature and
precipitation models. Copy output/weather/WeatherNetworkCoefficients.kt into the app to use it.

Inputs: the sea level pressure with the daily tide removed, its change over several past hours, how many hours of
history there are, the time of day and year, latitude, the local climate, and the clouds (or clear sky) the user logged
in the past hour and 1 to 4 hours ago.

Add --no-write to only report the scores. See scripts/weather_network.py for the experiment options (environment
variables) and the outputs.
"""
import os
import sys
from multiprocessing import Pool

import numpy as np

from scripts import weather_evaluation as evaluation, weather_features as samples, weather_network, weather_stations
from scripts.weather_network import FOLDS, Options, derive, longitude_fold, train_fold
from scripts.weather_paths import OUTPUT


def main():
    options = Options.from_environment()
    features = options.features
    should_write = "--no-write" not in sys.argv
    stations = [s for s in weather_stations.load_stations() if not options.stations or s["id"] in options.stations]
    rows = samples.load_rows(options, stations)
    station_ids = np.array([r["station"] for r in rows])
    sites = np.array([samples.SITES.get(s, s) for s in station_ids])
    histories = np.array([r["history"] for r in rows])
    unlogged = samples.no_skies(len(rows))
    sky_rng = np.random.default_rng(options.seed)
    skies = samples.observed_skies(rows)
    terms = samples.features(rows, histories, unlogged, options)
    X = np.column_stack([terms[n] for n in features])
    sky_terms = samples.features(rows, histories, skies, options)
    X_sky = np.column_stack([sky_terms[n] for n in features])
    Y, known = samples.labels(rows)

    # WHY: Random folds keep a held out station's neighbors in training, so they can't show whether the model
    # extrapolates to regions it never saw; longitude folds hold out 72-degree bands, whole continents at a time
    if options.fold_by == "longitude":
        longitudes = {s["id"]: s["longitude"] for s in weather_stations.load_stations()}
        fold_of_site = {site: longitude_fold(longitudes[site]) for site in set(sites)}
    else:
        order = np.random.default_rng(options.seed).permutation(sorted(set(sites)))
        fold_of_site = {site: i % FOLDS for i, site in enumerate(order)}
    fold = np.array([fold_of_site[site] for site in sites])

    rng = np.random.default_rng(options.seed)
    partial, usable = samples.partial_histories(histories, rng)
    augmented = samples.perturbed_histories(partial[usable], rng)
    augmented_terms = samples.features([r for r, u in zip(rows, usable) if u], augmented,
                                       samples.hide_skies(samples.subset_skies(skies, usable), sky_rng), options)
    hidden_sky_terms = samples.features(rows, histories, samples.hide_skies(skies, sky_rng), options)
    X_without_pressure, without_pressure_rows = samples.without_pressure(
        rows, histories, skies, np.random.default_rng(options.seed + 2), options)
    X_train = np.vstack([np.column_stack([hidden_sky_terms[n] for n in features]),
                         np.column_stack([augmented_terms[n] for n in features]), X_without_pressure])
    Y_train = np.vstack([Y, Y[usable], Y[without_pressure_rows]])
    known_train = np.vstack([known, known[usable], known[without_pressure_rows]]).astype(float)
    fold_train = np.concatenate([fold, fold[usable], fold[without_pressure_rows]])
    train_masks = [fold_train != k for k in range(FOLDS)] + [np.ones(len(X_train), bool)]
    with Pool(options.processes) as pool:
        *fold_networks, network = pool.map(
            train_fold, [(X_train, Y_train, known_train, m, options) for m in train_masks])
    unpruned = network
    network = network.pruned()

    perturbed_terms = samples.features(rows, samples.perturbed_histories(histories, np.random.default_rng(options.seed + 1)),
                                       unlogged, options)
    X_perturbed = np.column_stack([perturbed_terms[n] for n in features])

    Y, known = derive(Y, known)
    held_out = evaluation.held_out_predictions(fold_networks, X, fold)
    evaluation.report("Station readings", held_out, Y, known, fold, station_ids)
    evaluation.report("Station readings with phone noise, calibration offset and jumps",
                      evaluation.held_out_predictions(fold_networks, X_perturbed, fold), Y, known, fold, station_ids)
    has_sky = samples.has_logged_sky(skies)
    evaluation.report("Station readings with a logged sky, only where there is one",
                      evaluation.held_out_predictions(fold_networks, X_sky[has_sky], fold[has_sky]), Y[has_sky],
                      known[has_sky], fold[has_sky], station_ids[has_sky])
    sky_rows = [r for r, h in zip(rows, has_sky) if h]
    no_pressure_terms = samples.features(sky_rows, histories[has_sky], samples.subset_skies(skies, has_sky), options,
                                         has_pressure=False)
    X_no_pressure = np.column_stack([no_pressure_terms[n] for n in features])
    evaluation.report_with_thresholds(
        "Logged sky without pressure, with the thresholds for forecasts with pressure",
        evaluation.held_out_predictions(fold_networks, X_no_pressure, fold[has_sky]), held_out, Y, known, fold, has_sky)
    sky_types = np.any([types.any(1) for _, types in skies.values()], axis=0)
    evaluation.report_with_thresholds(
        "Logged cloud types without pressure, with the thresholds for forecasts with pressure",
        evaluation.held_out_predictions(fold_networks, X_no_pressure[sky_types[has_sky]], fold[sky_types]),
        held_out, Y, known, fold, sky_types)
    evaluation.report_sensitivity(held_out, Y, known, fold)
    evaluation.report_snow_rule(rows, Y, known)
    evaluation.report_dead_units(network, X)
    print(f"  pruned to {[len(bias) for _, bias in network.layers[:-1]]} hidden units, changing probabilities by at most "
          f"{np.abs(network.predict(X_perturbed) - unpruned.predict(X_perturbed)).max():.1e}")

    evaluation.report_cases(held_out, Y, known, rows, X, options)
    evaluation.probe(network, options)

    if should_write:
        os.makedirs(OUTPUT, exist_ok=True)
        coefficients, golden = os.path.join(OUTPUT, "WeatherNetworkCoefficients.kt"), os.path.join(OUTPUT, "weather_network_golden.csv")
        medium = evaluation.best_thresholds(held_out, Y, known)
        weather_network.write_kotlin(coefficients, network, features, evaluation.sensitivity_thresholds(held_out, known, medium),
                                     evaluation.storm_alert_thresholds(held_out, Y))
        weather_network.write_golden(golden, network, np.vstack([X_sky[:len(X_sky) // 2], X_no_pressure[:len(X_no_pressure) // 2]]), options)
        print(f"Wrote {coefficients} and {golden}")


if __name__ == "__main__":
    main()
