"""Chooses which tide gauges are most worth storing, using the corrections the app would apply (TideGaugeCorrections.kt)."""
import heapq

import numpy as np
from scipy.spatial import cKDTree

from scripts import progress
from scripts.tides import EARTH_RADIUS_KM, to_unit_vectors

# Degrees per hour
SPEEDS = {
    "M2": 28.984104, "S2": 30.0, "N2": 28.43973, "K1": 15.041069, "M4": 57.96821, "O1": 13.943035, "M6": 86.95232,
    "MK3": 44.025173, "S4": 60.0, "MN4": 57.423832, "NU2": 28.512583, "S6": 90.0, "MU2": 27.968208, "2N2": 27.895355,
    "OO1": 16.139101, "LAM2": 29.455626, "S1": 15.0, "M1": 14.496694, "J1": 15.5854435, "MM": 0.5443747,
    "SSA": 0.0821373, "SA": 0.0410686, "MSF": 1.0158958, "MF": 1.0980331, "RHO": 13.471515, "Q1": 13.398661,
    "T2": 29.958933, "R2": 30.041067, "2Q1": 12.854286, "P1": 14.958931, "2SM2": 31.015896, "M3": 43.47616,
    "L2": 29.528479, "2MK3": 42.92714, "K2": 30.082138, "M8": 115.93642, "MS4": 58.984104,
}
CONSTITUENTS = list(SPEEDS)

# Without the astronomical arguments, windows far apart in time stand in for different parts of the tidal cycles
_WINDOW_STARTS_HOURS = [0.0, 2500.0, 6100.0]
_WINDOW_HOURS = 72.0
_STEP_HOURS = 0.1
# A tide this close to the gauge's scores 1, and one this far scores 0
_GOOD_HOURS = 0.25
_BAD_HOURS = 1.0

# The constituents the app derives from larger ones instead of storing (MinorTideInference.kt), as the reference, the
# ratio to its amplitude, and the steps of phase from it, where a step is the phase from N2 to M2
_INFERRED = {
    "P1": ("K1", 0.331, 0.0),
    "T2": ("S2", 0.059, 0.0),
    "2N2": ("N2", 0.133, -1.0),
    "MU2": ("N2", 0.16, -0.87),
    "NU2": ("N2", 0.194, 0.13),
    "L2": ("M2", 0.028, 1.0),
}


def _infer(phasors):
    step = np.angle(phasors[CONSTITUENTS.index("M2")] * np.conj(phasors[CONSTITUENTS.index("N2")]))
    for constituent, (reference, ratio, steps) in _INFERRED.items():
        phasors[CONSTITUENTS.index(constituent)] = (
            ratio * phasors[CONSTITUENTS.index(reference)] * np.exp(1j * steps * step)
        )
    return phasors


class _Scorer:
    def __init__(self):
        speeds = np.radians([SPEEDS[c] for c in CONSTITUENTS])
        self.windows = []
        for start in _WINDOW_STARTS_HOURS:
            times = np.arange(start, start + _WINDOW_HOURS, _STEP_HOURS)
            self.windows.append(np.exp(1j * np.outer(times, speeds)).astype(np.complex64))

    def extrema(self, phasors):
        """The times (hours into each window) of the high and low tides of each of the phasors [points, constituents]."""
        output = [[] for _ in phasors]
        for basis in self.windows:
            heights = np.real(basis @ np.conj(phasors).T.astype(np.complex64))
            slopes = np.diff(heights, axis=0)
            for sign in (1, -1):
                turns = (sign * slopes[:-1] > 0) & (sign * slopes[1:] <= 0)
                points, rows = np.nonzero(turns.T)
                before, after = slopes[rows, points], slopes[rows + 1, points]
                times = (rows + 0.5 + before / (before - after)) * _STEP_HOURS
                bounds = np.searchsorted(points, np.arange(len(phasors) + 1))
                for i in range(len(phasors)):
                    output[i].append(times[bounds[i] : bounds[i + 1]])
        return output

    @staticmethod
    def score(expected, predicted):
        total, count = 0.0, 0
        for truth, guess in zip(expected, predicted):
            count += len(truth)
            if len(truth) == 0 or len(guess) == 0:
                continue
            after = np.minimum(np.searchsorted(guess, truth), len(guess) - 1)
            before = np.maximum(after - 1, 0)
            errors = np.minimum(np.abs(guess[after] - truth), np.abs(guess[before] - truth))
            total += np.clip((_BAD_HOURS - errors) / (_BAD_HOURS - _GOOD_HOURS), 0, 1).sum()
        return total / max(count, 1)


class Corrector:
    """The tide at points after the corrections of the gauges near them, as the app applies them."""

    def __init__(self, model, ratios, overtides, overtide_multiples, taper_km):
        """
        model: the model's phasors at each point [points, CONSTITUENTS]
        ratios: constituent to the gauge's tide divided by the model's, per point
        overtides: constituent to the gauge's relative overtide, per point
        overtide_multiples: constituent to the M2 and K1 multiples its phase is relative to
        """
        self.model = model
        self.taper_km = taper_km
        self.ratio_names = list(ratios)
        self.ratios = np.stack([ratios[c] for c in self.ratio_names], 1)
        self.overtides = np.stack([overtides[c] for c in overtides], 1)
        self.overtide_columns = [CONSTITUENTS.index(c) for c in overtides]
        self.multiples = [overtide_multiples[c] for c in overtides]

        # Which ratio corrects each constituent, where the last one is no correction
        cycles = {c: round(SPEEDS[c] * 24 / 360) for c in CONSTITUENTS}
        names = self.ratio_names
        by_cycles = {1: names.index("K1"), 2: names.index("M2"), 4: len(names)}
        self.sources = np.array(
            [names.index(c) if c in names else by_cycles.get(cycles[c], len(names) + 1) for c in CONSTITUENTS]
        )

    def correct(self, point, gauges, distances_km):
        if not gauges:
            return _infer(self.model[point].copy())
        strength = np.exp(-((distances_km[0] / self.taper_km) ** 2))
        weights = 1 / np.maximum(distances_km, 0.2) ** 2
        weights = weights / weights.sum()
        ratios = 1 + (weights @ self.ratios[gauges] - 1) * strength
        m2 = ratios[self.ratio_names.index("M2")]
        phasors = self.model[point] * np.concatenate([ratios, [m2 * m2, 1]])[self.sources]

        relative = weights @ self.overtides[gauges]
        m2_tide, k1_tide = phasors[CONSTITUENTS.index("M2")], phasors[CONSTITUENTS.index("K1")]
        for column, (m2_multiple, k1_multiple), value in zip(self.overtide_columns, self.multiples, relative):
            angle = np.angle(value) + m2_multiple * np.angle(m2_tide) + k1_multiple * np.angle(k1_tide)
            gauge_tide = np.abs(value) * np.abs(m2_tide) * np.exp(1j * angle)
            phasors[column] += (gauge_tide - phasors[column]) * strength
        return _infer(phasors)


def rank(latitudes, longitudes, measured, corrector, point_weights, neighbors, search_km, always_kept):
    """
    The indices of the gauges, with the ones that matter most to the tides at all of the gauges (per point_weights)
    first. Starting with every gauge, the one whose removal makes the tides worst the least is removed and ranked last,
    until only always_kept are left (which are not ordered).

    measured: the tide each gauge measures [gauges, CONSTITUENTS]
    neighbors, search_km: how many gauges the app uses, and how far it looks for them
    """
    scorer = _Scorer()
    count = len(latitudes)
    vectors = to_unit_vectors(latitudes, longitudes)
    tree = cKDTree(vectors)

    nearby = []
    for i, found in enumerate(tree.query_ball_point(vectors, 2 * np.sin(search_km / 2 / EARTH_RADIUS_KM))):
        found = np.array(found)
        chords = np.linalg.norm(vectors[found] - vectors[i], axis=1)
        distances = 2 * EARTH_RADIUS_KM * np.arcsin(np.minimum(chords / 2, 1))
        order = np.argsort(distances, kind="stable")
        nearby.append((found[order].tolist(), distances[order].tolist()))

    kept = np.ones(count, dtype=bool)

    def used_by(point, without=None):
        used = []
        for gauge, distance in zip(*nearby[point]):
            if kept[gauge] and gauge != without:
                used.append((gauge, distance))
                if len(used) == neighbors:
                    break
        return used

    def score(points, uses):
        phasors = np.stack(
            [corrector.correct(p, [g for g, _ in u], np.array([d for _, d in u])) for p, u in zip(points, uses)]
        )
        return np.array([scorer.score(expected[p], x) for p, x in zip(points, scorer.extrema(phasors))])

    expected = scorer.extrema(measured)
    chosen = [used_by(p) for p in range(count)]
    users = [set() for _ in range(count)]
    for point, used in enumerate(chosen):
        for gauge, _ in used:
            users[gauge].add(point)
    scores = score(range(count), chosen)

    def loss(gauge):
        points = list(users[gauge])
        if not points:
            return 0.0
        new_scores = score(points, [used_by(p, without=gauge) for p in points])
        return float(((scores[points] - new_scores) * point_weights[points]).sum())

    versions = np.zeros(count, dtype=int)
    queue = []

    def push(gauge):
        versions[gauge] += 1
        heapq.heappush(queue, (loss(gauge), gauge, versions[gauge]))

    removed = []
    with progress.progress("Ranking tide gauges", count - always_kept) as pbar:
        for gauge in range(count):
            push(gauge)

        while len(removed) < count - always_kept:
            _, gauge, version = heapq.heappop(queue)
            if not kept[gauge] or version != versions[gauge]:
                continue
            kept[gauge] = False
            removed.append(gauge)

            points = list(users[gauge])
            stale = set()
            if points:
                for point in points:
                    for other, _ in chosen[point]:
                        users[other].discard(point)
                        stale.add(other)
                    chosen[point] = used_by(point)
                    for other, _ in chosen[point]:
                        users[other].add(point)
                        stale.add(other)
                scores[points] = score(points, [chosen[p] for p in points])
            for other in stale:
                if kept[other]:
                    push(other)
            pbar.update(1)
    return np.concatenate([np.nonzero(kept)[0], np.array(removed[::-1], dtype=int)])
