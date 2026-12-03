import numpy as np

from scripts.weather import cache, features as samples, outputs as wo, stations as weather_stations
from scripts.weather.network import FOLDS, longitude_fold


def data_options(options):
    return options.fold_by, options.seed, options.stations, options.sample_hours


def build(options):
    return cache.cached("samples", data_options(options), lambda: build_samples(options))


def build_samples(options):
    """The samples as scripts/weather/network.py trains on them: the rows, the station of each row, X, the training
    matrix, the row each training row came from, and the fold of each row"""
    features = options.features
    stations = [s for s in weather_stations.load_stations() if not options.stations or s["id"] in options.stations]
    rows = samples.load_rows(options, stations)
    station_ids = np.array([r["station"] for r in rows])
    sites = np.array([samples.SITES.get(s, s) for s in station_ids])
    histories = np.array([r["history"] for r in rows])
    sky_rng = np.random.default_rng(options.seed)
    skies = samples.observed_skies(rows)
    X = np.column_stack([samples.features(rows, histories, samples.no_skies(len(rows)), options)[n] for n in features])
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
    source = np.concatenate([np.arange(len(rows)), np.flatnonzero(usable), without_pressure_rows])
    return rows, station_ids, X, X_train, source, fold


def row_targets(rows, options):
    return cache.cached("targets", data_options(options), lambda: wo.row_targets(rows))
