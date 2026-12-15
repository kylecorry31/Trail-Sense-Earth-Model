"""Chooses which tide points to store (tide gauges and EOT20 points between them), as the app interpolates them."""
import re

import numpy as np
from scipy.spatial import cKDTree

from scripts import tide_gauges
from scripts.tide_gauges import SPEEDS
from scripts.tides import EARTH_RADIUS_KM, to_unit_vectors

# The constituents that decide the times of the tides, which a point's error is measured with
ERROR_CONSTITUENTS = ["M2", "K1", "S2", "O1", "N2"]
# Added to the size of the tide when measuring a point's error relative to it, so tiny tides are not exaggerated (cm)
_ERROR_FLOOR = 1.0
_MIN_DISTANCE_KM = 0.2
# The share of the points removed in one round
_ROUND_SHARE = 0.1
# The error of a tide that is off by this long or more (hours)
_MAX_TIME_ERROR_HOURS = 1.0
# How many points the times of the tides are measured for at once
_TIME_CHUNK = 2000
_MAX_OUTLIER_NEIGHBORS = 6
# Neighbors with less M2 than this (cm) are too small for the time of their tides to mean anything
_MIN_NEIGHBOR_M2_CM = 10.0


def distances_km(tree, latitudes, longitudes, k):
    """The distances (km) and indices of the k closest points of the tree to each location."""
    chord, index = tree.query(to_unit_vectors(latitudes, longitudes), k=k)
    return 2 * EARTH_RADIUS_KM * np.arcsin(np.minimum(chord / 2, 1)), index


def interpolate(tree, phasors, latitudes, longitudes, neighbors, power, skip_self=False):
    """The phasors the app interpolates at the locations from the closest points (weighted by 1 / distance^power)."""
    k = neighbors + int(skip_self)
    distance, index = distances_km(tree, latitudes, longitudes, k)
    if skip_self:
        distance, index = distance[:, 1:], index[:, 1:]
    weights = 1 / np.maximum(distance, _MIN_DISTANCE_KM) ** power
    weights /= weights.sum(1, keepdims=True)
    return (weights[:, :, None] * phasors[index]).sum(1), index


def _leave_one_out_errors(latitudes, longitudes, phasors, columns, neighbors, power):
    """How far each point is from what the other points predict there, relative to its own tide, and its neighbors."""
    tree = cKDTree(to_unit_vectors(latitudes, longitudes))
    predicted, index = interpolate(tree, phasors[:, columns], latitudes, longitudes, neighbors, power, skip_self=True)
    actual = phasors[:, columns]
    errors = np.abs(predicted - actual).sum(1) / (np.abs(actual).sum(1) + _ERROR_FLOOR)
    return errors, index


def _with_inferred(phasors, stored):
    """The phasors of every constituent of the gauges file, from the stored ones and what the app infers from them."""
    full = np.zeros((len(phasors), len(tide_gauges.CONSTITUENTS)), phasors.dtype)
    for column, name in enumerate(stored):
        full[:, tide_gauges.CONSTITUENTS.index(name)] = phasors[:, column]
    return np.stack([tide_gauges.infer(row) for row in full])


def time_errors(truth, predicted, stored):
    """The average error (hours, up to an hour) of the times of the tides of each point's predicted phasors."""
    scorer = tide_gauges.Scorer()
    errors = np.zeros(len(truth))
    for start in range(0, len(truth), _TIME_CHUNK):
        part = slice(start, start + _TIME_CHUNK)
        expected = scorer.extrema(_with_inferred(truth[part], stored))
        guessed = scorer.extrema(_with_inferred(predicted[part], stored))
        for i, (tides_of_point, guesses) in enumerate(zip(expected, guessed)):
            errors[start + i] = _mean_time_error(tides_of_point, guesses)
    return errors


def _mean_time_error(expected, predicted):
    total, count = 0.0, 0
    for truth, guess in zip(expected, predicted):
        count += len(truth)
        if len(truth) == 0 or len(guess) == 0:
            total += len(truth) * _MAX_TIME_ERROR_HOURS
            continue
        after = np.minimum(np.searchsorted(guess, truth), len(guess) - 1)
        before = np.maximum(after - 1, 0)
        error = np.minimum(np.abs(guess[after] - truth), np.abs(guess[before] - truth))
        total += np.minimum(error, _MAX_TIME_ERROR_HOURS).sum()
    return total / max(count, 1)


def _take_unrelated(ordered, neighbor_index, limit, count):
    """
    Up to `limit` of the points, in order, with none that is a neighbor of another (so a point is not removed because
    of a neighbor that is also being removed in the same round), as the indices taken.
    """
    blocked = np.zeros(count, bool)
    taken = []
    for i in ordered:
        if len(taken) >= limit:
            break
        if not blocked[i]:
            taken.append(i)
            blocked[neighbor_index[i]] = True
            blocked[i] = True
    return taken


def drop_redundant_gauges(latitudes, longitudes, phasors, stored, max_error_hours, within_km, neighbors, power, never_dropped):
    """
    The indices of the gauges to keep, without the ones whose tide times the others predict within max_error_hours
    and that are within within_km of another gauge. The gauges flagged in never_dropped are always kept. The most
    predictable are dropped first, and not next to each other in the same round, so a gauge is not dropped because of
    one that is also being dropped.
    """
    alive = np.arange(len(latitudes))
    while True:
        tree = cKDTree(to_unit_vectors(latitudes[alive], longitudes[alive]))
        predicted, index = interpolate(
            tree, phasors[alive], latitudes[alive], longitudes[alive], neighbors, power, skip_self=True
        )
        errors = time_errors(phasors[alive], predicted, stored)
        nearest, _ = distances_km(tree, latitudes[alive], longitudes[alive], 2)
        candidates = np.nonzero((errors < max_error_hours) & (nearest[:, 1] < within_km) & ~never_dropped[alive])[0]
        if len(candidates) == 0:
            return alive
        dropped = _take_unrelated(candidates[np.argsort(errors[candidates])], index, len(candidates), len(alive))
        alive = np.delete(alive, dropped)


def rank_by_predictability(latitudes, longitudes, phasors, columns, neighbors, power, protected=0):
    """
    The indices of the points with the least predictable first. The most predictable (from the others) are removed
    first, in rounds, and are ranked last. The first `protected` points are never removed, so they are ranked first.
    """
    alive = np.arange(len(latitudes))
    removed = []
    while len(alive) > neighbors + 1:
        errors, index = _leave_one_out_errors(
            latitudes[alive], longitudes[alive], phasors[alive], columns, neighbors, power
        )
        errors[alive < protected] = np.inf
        removable = np.argsort(errors)[: np.count_nonzero(np.isfinite(errors))]
        quota = max(1, int(len(alive) * _ROUND_SHARE))
        dropped = _take_unrelated(removable, index, quota, len(alive))
        if not dropped:
            break
        removed.extend(alive[dropped])
        alive = np.delete(alive, dropped)
    return np.concatenate([np.sort(alive), np.array(removed[::-1], dtype=int)])


def station_ids(names):
    """The NOAA station ID in the name of each TICON-4 gauge from NOAA (like boston-8443970-usa-noaa), or "" for others."""
    return np.array([m.group(1) if (m := re.search(r"-(\d{7})-usa-noaa$", name)) else "" for name in names])


def find_outliers(latitudes, longitudes, m2, ids, candidates, radius_km, max_neighbor_spread_minutes, min_minutes, min_m2_cm):
    """
    The indices of the candidates (indices into the arrays) whose M2 tide is more than min_minutes earlier or later than
    the tide of the gauges around them (within radius_km, at most the closest 6), which agree with each other within
    max_neighbor_spread_minutes, and the minutes each is off by. Gauges with the same station ID are the same gauge
    (NOAA's and the copy of it in TICON-4), so they are not neighbors. A candidate needs at least 2 neighbors and min_m2_cm
    of M2.
    """
    vectors = to_unit_vectors(latitudes, longitudes)
    tree = cKDTree(vectors)
    chord = 2 * np.sin(radius_km / 2 / EARTH_RADIUS_KM)
    minutes_per_radian = 60 / np.radians(SPEEDS["M2"])
    flagged, offsets = [], []
    for i in candidates:
        if np.abs(m2[i]) < min_m2_cm:
            continue
        nearby = [
            j for j in tree.query_ball_point(vectors[i], chord)
            if j != i and np.abs(m2[j]) >= _MIN_NEIGHBOR_M2_CM and not (ids[i] != "" and ids[i] == ids[j])
        ]
        if len(nearby) < 2:
            continue
        nearby = sorted(nearby, key=lambda j: np.linalg.norm(vectors[i] - vectors[j]))[:_MAX_OUTLIER_NEIGHBORS]
        times = np.array([np.angle(m2[j] * np.conj(m2[nearby[0]])) * minutes_per_radian for j in nearby])
        if times.max() - times.min() > max_neighbor_spread_minutes:
            continue
        consensus = sum(m2[j] / np.abs(m2[j]) for j in nearby)
        offset = np.angle(m2[i] / np.abs(m2[i]) * np.conj(consensus / np.abs(consensus))) * minutes_per_radian
        if abs(offset) > min_minutes:
            flagged.append(i)
            offsets.append(offset)
    return np.array(flagged, dtype=int), np.array(offsets)


def within_km_of(latitudes, longitudes, other_latitudes, other_longitudes, distance_km):
    """Whether each point is within distance_km of any of the other points."""
    tree = cKDTree(to_unit_vectors(other_latitudes, other_longitudes))
    distance, _ = distances_km(tree, latitudes, longitudes, 1)
    return distance <= distance_km
