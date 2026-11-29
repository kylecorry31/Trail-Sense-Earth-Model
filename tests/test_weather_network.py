import csv
import os
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts import weather_network
from scripts.weather_network import CONDITIONS, FORECASTS, Network, Options, SOFTMAX_GROUPS

DATA = Path(__file__).resolve().parent / "data" / "weather"
LIVE_MODEL = (Path(os.environ.get("TRAIL_SENSE_DIR", Path(__file__).resolve().parent.parent.parent / "Trail-Sense"))
              / "app" / "src" / "main" / "java" / "com" / "kylecorry" / "trail_sense" / "tools" / "weather" / "domain"
              / "forecasting" / "model" / "WeatherNetworkCoefficients.kt")
LIVE_RESOURCES = LIVE_MODEL.parents[10] / "test" / "resources"
# WHY: The app moved the golden outputs from weather_benchmark to weather, and older checkouts still have them there
LIVE_GOLDEN = next((path for path in (LIVE_RESOURCES / "weather" / "weather_network_golden.csv",
                                      LIVE_RESOURCES / "weather_benchmark" / "weather_network_golden.csv")
                    if path.exists()), LIVE_RESOURCES / "weather" / "weather_network_golden.csv")

# The copy of the app's network kept here, and the app's current one so a retrained app network can't drift from this code
SOURCES = [pytest.param(DATA / "WeatherNetworkCoefficients.kt", DATA / "weather_network_golden.csv", id="copy")]
if LIVE_MODEL.exists() and LIVE_GOLDEN.exists():
    SOURCES.append(pytest.param(LIVE_MODEL, LIVE_GOLDEN, id="trail-sense"))


def read_golden(path, features):
    with open(path) as f:
        rows = list(csv.reader(f))
    assert rows[0] == features + CONDITIONS
    values = np.array(rows[1:], float)
    return values[:, :len(features)], values[:, len(features):]


@pytest.mark.parametrize("coefficients,golden", SOURCES)
def test_gives_the_golden_outputs_of_the_app_network(coefficients, golden):
    network = weather_network.read_kotlin(coefficients)
    inputs, expected = read_golden(golden, network.features)

    np.testing.assert_allclose(network.predict(inputs), expected, atol=1e-5)
    np.testing.assert_allclose(network.predict(inputs, np.float32), expected, atol=1e-5)


@pytest.mark.parametrize("coefficients,golden", SOURCES)
def test_reads_every_threshold_of_the_app_network(coefficients, golden):
    network = weather_network.read_kotlin(coefficients)

    assert set(network.thresholds) == set(FORECASTS)
    for levels in [*network.thresholds.values(), network.alert_thresholds]:
        assert levels["high"] <= levels["medium"] <= levels["low"]


def test_outputs_in_a_softmax_group_add_up_to_at_most_one():
    network = weather_network.read_kotlin(DATA / "WeatherNetworkCoefficients.kt")
    inputs, _ = read_golden(DATA / "weather_network_golden.csv", network.features)
    probability = network.predict(inputs * 3)

    for group in SOFTMAX_GROUPS:
        assert (probability[:, [CONDITIONS.index(c) for c in group]].sum(1) <= 1 + 1e-9).all()


def test_writes_a_kotlin_file_that_reads_back_to_the_same_network(tmp_path):
    rng = np.random.default_rng(3)
    options = Options(hidden_layers=(6, 5))
    features = options.features
    network = Network(rng.normal(size=len(features)), rng.uniform(0.5, 2, len(features)), [
        (rng.normal(size=(len(features), 6)), rng.normal(size=6)),
        (rng.normal(size=(6, 5)), rng.normal(size=5)),
        (rng.normal(size=(5, len(CONDITIONS))), rng.normal(size=len(CONDITIONS))),
    ])
    medium = {name: 0.2 + 0.01 * i for i, name in enumerate(FORECASTS)}
    thresholds = {"low": {n: v + 0.05 for n, v in medium.items()}, "medium": medium,
                  "high": {n: v - 0.05 for n, v in medium.items()}}
    alert = {"low": 0.3, "medium": 0.2, "high": 0.1}
    path = tmp_path / "WeatherNetworkCoefficients.kt"

    weather_network.write_kotlin(path, network, features, thresholds, alert)
    read = weather_network.read_kotlin(path)

    raw = rng.normal(size=(20, len(features)))
    np.testing.assert_allclose(read.predict(raw), network.predict(raw), atol=1e-5)
    assert read.features == features
    assert read.thresholds["precipitation_next_3h"]["medium"] == pytest.approx(medium["precipitation_next_3h"], rel=1e-6)
    assert read.alert_thresholds == pytest.approx(alert, rel=1e-6)


def test_training_reduces_the_error_of_a_learnable_label():
    rng = np.random.default_rng(0)
    X = rng.normal(size=(2000, 4))
    Y = np.zeros((2000, len(CONDITIONS)))
    Y[:, CONDITIONS.index("thunderstorm_next_12h")] = X[:, 0] > 0
    options = Options(hidden_layers=(8,), epochs=60)

    network = weather_network.train(X, Y, np.ones_like(Y), options)
    chance = network.predict(X)[:, CONDITIONS.index("thunderstorm_next_12h")]

    assert chance[X[:, 0] > 0].mean() > 0.7 > 0.3 > chance[X[:, 0] <= 0].mean()


def test_reads_the_options_from_the_environment(monkeypatch):
    monkeypatch.setenv("WEATHER_FOLDS", "longitude")
    monkeypatch.setenv("WEATHER_HIDDEN_LAYERS", "16,8")
    monkeypatch.setenv("WEATHER_SEED", "3")

    options = Options.from_environment()

    assert (options.fold_by, options.hidden_layers, options.seed) == ("longitude", (16, 8), 3)


def test_holds_out_random_sites_by_default():
    assert Options.from_environment().fold_by == "site"


@pytest.mark.parametrize("longitude,fold", [(-180, 0), (-108.1, 0), (-108, 1), (0, 2), (107.9, 3), (108, 4), (179.9, 4)])
def test_holds_out_72_degree_bands_of_longitude(longitude, fold):
    assert weather_network.longitude_fold(longitude) == fold
