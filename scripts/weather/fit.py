import dataclasses
import time

import numpy as np
import torch

from scripts.weather import dataset, features as samples, network as wn, outputs as wo, torch_trainer

BUCKETS = ((0, 3), (3, 12), (12, 24))
GROUPS = {
    "precipitation": [(kind, bucket, 0) for bucket in BUCKETS for kind in ("wet", "snow")],
    "wind": [("wind", bucket, b) for bucket in BUCKETS[:2] for b in (1, 2, 3)],
    "cloud": [("cloud", bucket, b) for bucket in BUCKETS for b in (1, 2, 3)],
    "thunder": [("thunder", bucket, 0) for bucket in ((0, 3), (3, 12))],
    "storm": [("storm", bucket, 0) for bucket in wo.STORM_BUCKETS],
    "temperature": [(kind, (0, 24), b) for kind in ("tmax", "tmin") for b in range(1, len(wo.TEMPERATURE_EDGES) + 1)],
}


def log(*args):
    print(f"[{time.strftime('%H:%M:%S')}]", *args, flush=True)


def train_group(specs, targets, X_train, X, X_sky, source, fold, options, with_final):
    """The held out chances without and with the logged sky, and the network trained on every row"""
    names = [wo.output_name(*s) for s in specs]
    wn.use_outputs(names, wo.softmax_groups(specs))
    Y, known = wo.label_matrix(specs, targets)
    masks = [fold[source] != k for k in range(wn.FOLDS)]
    if with_final:
        masks.append(np.ones(len(source), bool))
    networks = torch_trainer.train_folds(X_train, Y[source], known[source].astype(float), masks, options)
    torch.cuda.empty_cache()
    folds = networks[:wn.FOLDS]
    return wn.held_out(folds, X, fold, len(names)), wn.held_out(folds, X_sky, fold, len(names)), \
        networks[-1] if with_final else None


def fit_fold_type(fold_by, base_options):
    options = dataclasses.replace(base_options, fold_by=fold_by)
    log(f"loading {fold_by} folds")
    rows, station_ids, X, X_train, source, fold = dataset.build(options)
    targets, _, _ = dataset.row_targets(rows, options)
    histories = np.array([r["history"] for r in rows])
    skies = samples.observed_skies(rows)
    shown = samples.hide_skies(skies, np.random.default_rng(options.seed + 5), 1.0)
    X_sky = np.column_stack([samples.features(rows, histories, shown, options)[n] for n in options.features])
    held, held_sky, finals = {}, {}, {}
    for group, specs in GROUPS.items():
        log(f"{fold_by} folds, {group}")
        held[group], held_sky[group], finals[group] = train_group(
            specs, targets, X_train, X, X_sky, source, fold, options, with_final=fold_by == "site")
    return dict(rows=rows, stations=station_ids, fold=fold, targets=targets, held=held, held_sky=held_sky,
                has_sky=samples.has_logged_sky(skies), finals=finals)


def displayed(run, key="held"):
    """{label: (observed, valid, chance)} for every displayed chance of a run"""
    result = {}
    for group, specs in GROUPS.items():
        for j in range(len(specs)):
            label, observed, valid, chance = wo.view(specs, j, run["targets"], run[key][group])
            result[label] = (observed, valid, chance)
    return result


def bin_means(targets):
    """{kind: the mean anomaly of each temperature bin}, which turns the bin chances into an expected anomaly"""
    means = {}
    for kind in wo.TEMPERATURES:
        value, known = targets[(kind, (0, 24))]
        bins = wo.bin_of(kind, value[known])
        means[kind] = np.array([value[known][bins == b].mean() for b in range(len(wo.TEMPERATURE_EDGES) + 1)])
    return means


def expected_anomaly(chances, kind, means):
    """The expected anomaly from the chance of each explicit bin of kind (columns of the temperature network)"""
    specs = GROUPS["temperature"]
    columns = [j for j, s in enumerate(specs) if s[0] == kind]
    explicit = chances[:, columns]
    return (1 - explicit.sum(1)) * means[kind][0] + explicit @ means[kind][1:]


def report_temperature(runs, means):
    print("\ntemperature: mean absolute error of the expected anomaly against the normal (anomaly 0), in degrees")
    for fold_by, run in runs.items():
        bands = wo.latitude_bands(run["rows"])
        for kind in wo.TEMPERATURES:
            value, known = run["targets"][(kind, (0, 24))]
            estimate = expected_anomaly(run["held"]["temperature"], kind, means)
            error = lambda rows: (np.abs(estimate - value)[known & rows].mean(), np.abs(value)[known & rows].mean())
            text = ", ".join(f"{name} {error(rows)[0]:.2f} vs {error(rows)[1]:.2f}" for name, rows in bands.items())
            overall = error(np.ones(len(value), bool))
            print(f"  {fold_by} {kind}: {overall[0]:.2f} vs {overall[1]:.2f} | {text}", flush=True)


def held_out_chances(run, key):
    return {label: (observed, valid, chance.astype(np.float32))
            for label, (observed, valid, chance) in displayed(run, key).items()}


def fit(options):
    """
    (model, held): the networks trained on every station, without calibration, and for each fold type the held out
    chances (without and with a logged sky) the calibration is fitted on
    """
    runs = {fold_by: fit_fold_type(fold_by, options) for fold_by in ("site", "longitude")}
    held = {fold_by: dict(fold=run["fold"], bands=wo.latitude_bands(run["rows"]), has_sky=run["has_sky"],
                          chances=held_out_chances(run, "held"), sky_chances=held_out_chances(run, "held_sky"))
            for fold_by, run in runs.items()}
    means = bin_means(runs["site"]["targets"])
    report_temperature(runs, means)
    model = dict(features=list(options.features), temperature_bin_means=means, groups={
        group: dict(specs=specs, network=runs["site"]["finals"][group], names=[wo.output_name(*s) for s in specs])
        for group, specs in GROUPS.items()})
    return model, held
