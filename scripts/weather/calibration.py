"""
Fitting and scoring the maps that turn the networks' chances into calibrated chances. A map is non-decreasing and
piecewise linear through KNOTS points (flat beyond them).
"""
import numpy as np

from scripts.weather import evaluation, outputs as wo
from scripts.weather.network import FOLDS

# WHY: The app reads exactly this many knots per map (WeatherNetwork.kt KNOTS)
KNOTS = 16
BAND_OUTPUTS = ("wind", "cloud")
MINIMUM_ROWS = 3000
MINIMUM_EVENTS = 100
MINIMUM_BAND_ROWS = 2000
TAIL_KNOTS = 4
TAIL_ROWS = 2000


def knot_groups(order):
    """The rows in order (lowest chance first) split into KNOTS groups: KNOTS - TAIL_KNOTS - 1 equal groups, then the
    top equal share split into TAIL_KNOTS + 1 groups that shrink geometrically to TAIL_ROWS rows, so the rare high
    chances get knots of their own instead of being flattened into the top group"""
    rows = len(order)
    equal_groups = KNOTS - TAIL_KNOTS
    top = rows // equal_groups
    if top < TAIL_KNOTS + 1:
        return np.array_split(order, KNOTS)
    smallest = min(TAIL_ROWS, top / (TAIL_KNOTS + 1))
    above = top * (smallest / top) ** (np.arange(1, TAIL_KNOTS + 1) / TAIL_KNOTS)
    edges = np.concatenate([np.linspace(0, rows - top, equal_groups), rows - above, [rows]]).round().astype(int)
    if np.any(np.diff(edges) <= 0):
        return np.array_split(order, KNOTS)
    return np.split(order, edges[1:-1])


def knot_map(chance, observed):
    """(centers, rates): a non-decreasing map from a chance to the observed rate, through the KNOTS groups of
    knot_groups"""
    parts = knot_groups(np.argsort(chance))
    centers = np.array([chance[p].mean() for p in parts])
    rates = pool_adjacent([observed[p].mean() for p in parts], [len(p) for p in parts])
    return centers, np.asarray(rates, float)


def apply_map(knots, chance):
    return np.interp(chance, *knots)


def pool_adjacent(values, weights):
    """The closest non-decreasing values to values, weighted by weights (pool adjacent violators)"""
    blocks = []
    for value, weight in zip(values, weights):
        blocks.append([value, weight, 1])
        while len(blocks) > 1 and blocks[-2][0] > blocks[-1][0]:
            value2, weight2, count2 = blocks.pop()
            value1, weight1, count1 = blocks.pop()
            blocks.append([(value1 * weight1 + value2 * weight2) / (weight1 + weight2), weight1 + weight2,
                           count1 + count2])
    return np.repeat([b[0] for b in blocks], [b[2] for b in blocks])


def cross_fitted(chance, observed, valid, fold, method):
    """The chances corrected by a map fitted on the held out chances of the other folds"""
    corrected = chance.copy()
    for k in range(FOLDS):
        fit = valid & (fold != k)
        corrected[fold == k] = method(chance[fit], observed[fit].astype(float))(chance[fold == k])
    return corrected


def calibration_error(chance, observed, valid):
    """The mean gap between the chance and the observed rate in tenths of the chances, weighted by their size"""
    values, truth = chance[valid], observed[valid]
    return float(sum(len(p) * abs(values[p].mean() - truth[p].mean())
                     for p in np.array_split(np.argsort(values), 10)) / len(values))


def maps_for(chance, observed, valid, rows, fallback):
    """The map fitted to the valid rows in rows, or the fallback where there are too few rows or events"""
    fit_rows = valid & rows
    if fit_rows.sum() < MINIMUM_ROWS or observed[fit_rows].sum() < MINIMUM_EVENTS:
        return fallback
    return knot_map(chance[fit_rows], observed[fit_rows].astype(float))


def global_fixed(chance, observed, valid, fold):
    fixed = chance.copy()
    for k in range(FOLDS):
        knots = knot_map(chance[valid & (fold != k)], observed[valid & (fold != k)].astype(float))
        fixed[fold == k] = apply_map(knots, chance[fold == k])
    return fixed


def band_fixed(chance, observed, valid, fold, bands):
    fixed = chance.copy()
    for k in range(FOLDS):
        other = fold != k
        fallback = knot_map(chance[valid & other], observed[valid & other].astype(float))
        for rows in bands.values():
            knots = maps_for(chance, observed, valid, rows & other, fallback)
            target = rows & (fold == k)
            fixed[target] = apply_map(knots, chance[target])
    return fixed


def worst_band_error(chance, observed, valid, bands):
    errors = [calibration_error(chance, observed, valid & rows) for rows in bands.values()
              if (valid & rows).sum() >= MINIMUM_BAND_ROWS]
    return max(errors, default=np.nan)


def scores(chance, observed, valid, bands):
    return (calibration_error(chance, observed, valid),
            evaluation.brier_skill_score(chance[valid], observed[valid]), worst_band_error(chance, observed, valid, bands))


def calibrate(held):
    """{label: map entry} for every displayed chance but the temperatures, from the held out chances of fit.fit"""
    calibration = {}
    print("per displayed chance, on longitude folds then site folds: calibration error / Brier skill / worst band error "
          "for none -> one map -> band maps; the choice")
    for label in held["site"]["chances"]:
        if label.startswith(wo.TEMPERATURES):
            continue
        parts = []
        for fold_by in ("longitude", "site"):
            data = held[fold_by]
            observed, valid, chance = data["chances"][label]
            chance = chance.astype(float)
            versions = {"none": chance, "global": global_fixed(chance, observed, valid, data["fold"]),
                        "band": band_fixed(chance, observed, valid, data["fold"], data["bands"])}
            results = [scores(c, observed, valid, data["bands"]) for c in versions.values()]
            parts.append(f"{fold_by}: " + " -> ".join("{:.4f}/{:.3f}/{:.4f}".format(*r) for r in results))
        use_bands = label.startswith(BAND_OUTPUTS)
        pooled = {fold_by: held[fold_by]["chances"][label] for fold_by in held}
        chance = np.concatenate([pooled[f][2][pooled[f][1]] for f in pooled]).astype(float)
        observed = np.concatenate([pooled[f][0][pooled[f][1]] for f in pooled]).astype(float)
        all_rows = np.ones(len(chance), bool)
        fallback = knot_map(chance, observed)
        if use_bands:
            row_bands = {name: np.concatenate([held[f]["bands"][name][pooled[f][1]] for f in pooled])
                         for name in held["site"]["bands"]}
            calibration[label] = dict(kind="band", maps={name: maps_for(chance, observed, all_rows, rows, fallback)
                                                          for name, rows in row_bands.items()})
        else:
            calibration[label] = dict(kind="global", maps={"all": fallback})
        logged = {f: held[f]["sky_chances"][label] for f in held}
        rows = {f: logged[f][1] & held[f]["has_sky"] for f in held}
        calibration[label]["sky"] = knot_map(
            np.concatenate([logged[f][2][rows[f]] for f in held]).astype(float),
            np.concatenate([logged[f][0][rows[f]] for f in held]).astype(float))
        print(f"  {label:26s} " + " | ".join(parts) + f" | {'bands' if use_bands else 'one map'}", flush=True)
    return calibration


def size_kb(model):
    """The size of the networks and calibration maps as floats"""
    values = sum(2 * KNOTS * (len(c["maps"]) + 1) for c in model["calibration"].values())
    parameters = sum(sum(w.size + b.size for w, b in g["network"].layers) for g in model["groups"].values())
    return (parameters + values) * 4 / 1000
