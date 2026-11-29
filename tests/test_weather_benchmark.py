import math
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts import weather_benchmark as benchmark


def test_random_matches_kotlin_random():
    expected = {"PVD": [0.8441572, 0.88321215, 0.3413608], "EGLL": [0.6525753, 0.736512, 0.3016466],
                "MSY_IDA_2021": [0.38574946, 0.8521058, 0.27360028]}
    for name, floats in expected.items():
        random = benchmark.KotlinRandom(benchmark.java_hash(name))
        assert [random.next_float() for _ in floats] == pytest.approx(floats, abs=1e-7)


def test_hashes_strings_like_java():
    assert benchmark.java_hash("PVD") == 79614
    assert benchmark.java_hash("MSY_IDA_2021") == -1440944542


def scalar_loess(xs, ys, smoothness, span_distance):
    """A direct translation of LoessFilter2D.filter with a point at a time, to check the vectorized one"""
    f32, n = np.float32, len(xs)
    lo_x, hi_x, lo_y, hi_y = min(xs), max(xs), min(ys), max(ys)
    nx = [(v - lo_x) / (hi_x - lo_x) for v in xs]
    ny = [(v - lo_y) / (hi_y - lo_y) for v in ys]
    size = max(int(math.floor(f32(smoothness) * f32(n))), 10)
    max_distance = f32(abs(span_distance / (hi_x - lo_x)))
    result, residuals, robustness = list(ny), [f32(0)] * n, [f32(1)] * n
    for iteration in range(2):
        for i in range(n):
            start = end = i
            while end - start < size:
                d_start = abs(nx[start] - nx[i]) if start > 0 else math.inf
                d_end = abs(nx[end] - nx[i]) if end < n else math.inf
                if min(d_start, d_end) >= max_distance:
                    break
                start, end = (start - 1, end) if d_start <= d_end else (start, end + 1)
            if end - start < 2:
                continue
            sums = np.zeros(5)
            for j in range(start, end):
                dx = float(nx[j]) - float(nx[i])
                x = abs(dx) / float(max_distance)
                weight = 0.0 if x >= 1 else (1 - x ** 3) ** 3 * float(robustness[j])
                y = float(ny[j])
                sums += weight * np.array([1, dx, dx * dx, y, dx * y])
            if sums[0] <= 0:
                continue
            mean_x, mean_y = sums[1] / sums[0], sums[3] / sums[0]
            variance = sums[2] / sums[0] - mean_x ** 2
            fits = variance > 0 and math.sqrt(variance) >= 1e-12 and variance >= 1e-5 * float(max_distance) ** 2
            slope = (sums[4] / sums[0] - mean_x * mean_y) / variance if fits else 0.0
            result[i] = f32(mean_y - slope * mean_x)
            residuals[i] = abs(ny[i] - result[i])
        if iteration == 1:
            break
        ordered = sorted(residuals)
        scale = f32(6) * max(ordered[int(f32(n - 1) * f32(0.5))], benchmark.RESOLUTION)
        robustness = [f32(0) if r / scale >= 1 else (1 - (r / scale) ** 2) ** 2 for r in residuals]
    return np.array([lo_y + (hi_y - lo_y) * r for r in result], np.float32)


def test_vectorized_loess_matches_a_point_at_a_time_loess():
    rng = np.random.default_rng(5)
    xs = np.cumsum(rng.uniform(0.3, 1.2, 70)).astype(np.float32)
    ys = (1010 + np.sin(xs / 6) * 3 + rng.normal(0, 0.3, 70)).astype(np.float32)
    ys[20] += 4

    actual = benchmark.loess_filter(xs, ys, np.float32(0.25), np.float32(2.5))

    np.testing.assert_allclose(actual, scalar_loess(list(xs), list(ys), np.float32(0.25), np.float32(2.5)), atol=1e-4)


def test_smoothing_keeps_a_straight_line_and_reduces_noise():
    seconds = np.arange(0, 48 * 3600, 3600, dtype=np.int64)
    line = (1000 + seconds / 3600 * 0.1).astype(np.float32)
    noisy = line + np.random.default_rng(1).normal(0, 0.3, len(line)).astype(np.float32)

    assert np.abs(benchmark.smooth_pressures(seconds, line) - line).max() < 1e-2
    assert np.abs(benchmark.smooth_pressures(seconds, noisy) - line).mean() < np.abs(noisy - line).mean()


def test_finds_the_first_index_like_the_kotlin_benchmark():
    times = [10, 20, 20, 30]

    assert benchmark.first_at_or_after(times, 5) == 0
    assert benchmark.first_at_or_after(times, 25) == 3
    assert benchmark.first_after(times, 20) == 3
    assert benchmark.first_after(times, 30) == 4


def test_scores_a_contingency_table():
    table = benchmark.Contingency(hits=20, false_alarms=10, misses=5, correct_negatives=65)

    metrics = table.metrics("x")

    assert metrics["x_pod"] == pytest.approx(0.8)
    assert metrics["x_far"] == pytest.approx(1 / 3)
    assert metrics["x_csi"] == pytest.approx(20 / 35)
    assert metrics["x_hss"] == pytest.approx(0.625, abs=1e-9)
    assert math.isnan(benchmark.Contingency().metrics("x")["x_hss"])


def test_averages_station_skill_without_undefined_scores():
    means = benchmark.station_means({"A": {"x_hss": 0.2}, "B": {"x_hss": 0.4}, "C": {"x_hss": math.nan}})

    assert means == {"station_mean_x_hss": pytest.approx(0.3)}
