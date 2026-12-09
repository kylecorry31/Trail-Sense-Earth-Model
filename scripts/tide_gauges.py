"""Tidal constituents of the tide gauges, and how the times of the tides they produce are measured."""
import numpy as np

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


def infer(phasors):
    step = np.angle(phasors[CONSTITUENTS.index("M2")] * np.conj(phasors[CONSTITUENTS.index("N2")]))
    for constituent, (reference, ratio, steps) in _INFERRED.items():
        phasors[CONSTITUENTS.index(constituent)] = (
            ratio * phasors[CONSTITUENTS.index(reference)] * np.exp(1j * steps * step)
        )
    return phasors


class Scorer:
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
