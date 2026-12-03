"""
The forecaster checks the weather model must pass before it ships, on real mid latitude samples with a full pressure
history whose pressure is replaced by a made-up history:

- falling pressure: pressure that changed at 0, -2, -4 and -7 hPa per 3 hours over the last 6 hours (steady before;
  the Met Office tendency bands) must not lower the mean chance of precipitation, wind or a storm as the fall gets
  faster, with and without a logged sky, and a 4 hPa fall must not lower it below steady for most samples
- rising pressure (+2 hPa per 3 hours) must lower the chance of precipitation and a storm in 3 to 12 hours below steady
  (it will improve) and must not lower the chance of wind (wind follows the size of the change; a fast rise comes behind
  a cold front with gusts and showers, so the next 3 hours are not checked)
- pressure level: steady pressure at 998 hPa must not give a lower chance of precipitation or a storm than at 1028 hPa
- logged sky: cumulonimbus must raise the chance of thunder and a storm over a clear sky, and nimbostratus the chance of
  precipitation, with and without pressure
"""
import numpy as np

from scripts.weather import dataset, network as wn, outputs as wo

SAMPLES = 3000
CHANGES = (2, 0, -2, -4, -7)
CHANGE_HOURS = 6
MOST = 0.8
CHECKED = {"precipitation": [("wet", (0, 3), 0), ("wet", (3, 12), 0)],
           "wind": [("wind", (0, 3), 1), ("wind", (3, 12), 1)],
           "storm": [("storm", (0, 3), 0), ("storm", (3, 12), 0)],
           "thunder": [("thunder", (0, 3), 0), ("thunder", (3, 12), 0)]}
SKY_COLUMNS = [n for n in wn.BASE_FEATURES if n.startswith(tuple(f"{w}_" for w in wn.LOGGED_SKY_WINDOWS))]


def chance(model, group, spec, X):
    """The chance of the output spec (kind, bucket, at least bin) from the group's network"""
    specs = model["groups"][group]["specs"]
    wn.use_outputs([wo.output_name(*s) for s in specs], wo.softmax_groups(specs))
    probability = model["groups"][group]["network"].predict(X)
    kind, bucket, b = spec
    columns = [j for j, s in enumerate(specs) if s[0] == kind and s[1] == bucket and s[2] >= b]
    return probability[:, columns].sum(1)


def with_changes(X, features, change):
    X = X.copy()
    for h in wn.DIFFERENCE_HOURS:
        X[:, features.index(f"pressure_difference_{h}h")] = change * min(h, CHANGE_HOURS) / 3
    return X


def with_sky(X, features, clouds):
    X = X.copy()
    X[:, [features.index(n) for n in SKY_COLUMNS]] = 0
    for name in clouds:
        X[:, features.index(f"recent_{name}")] = 1
    return X


def without_pressure(X, features):
    X = X.copy()
    X[:, [features.index(n) for n in features if n.startswith("pressure") or n == "has_pressure"]] = 0
    return X


def report(name, passed):
    print(f"  {'PASS' if passed else 'FAIL'}  {name}", flush=True)
    return passed


def check(model, options):
    features = model["features"]
    rows, _, X, _, _, _ = dataset.build(options)
    latitude = np.abs(np.array([r["latitude"] for r in rows], float))
    full = (latitude >= 35) & (latitude < 55) & (X[:, features.index("pressure_history_hours")] >= 48)
    candidates = np.flatnonzero(full)
    picked = np.random.default_rng(0).choice(candidates, min(SAMPLES, len(candidates)), replace=False)
    base = X[picked]
    results = []

    for mode, sky in (("no sky logged", []), ("cumulus logged", ["cumulus"])):
        sky_base = with_sky(base, features, sky)
        for group in ("precipitation", "wind", "storm"):
            for spec in CHECKED[group]:
                chances = [chance(model, group, spec, with_changes(sky_base, features, c)) for c in CHANGES]
                means = dict(zip(CHANGES, (c.mean() for c in chances)))
                falling = [means[c] for c in CHANGES if c <= 0]
                grows_with_fall = all(a <= b + 1e-4 for a, b in zip(falling, falling[1:]))
                most = (chances[CHANGES.index(-4)] >= chances[CHANGES.index(0)] - 1e-4).mean()
                if group == "wind":
                    rise_rule, rise_text = means[2] >= means[0], "rise raises it"
                elif spec[1][0] >= 3:
                    rise_rule, rise_text = means[2] < means[0], "rise lowers it"
                else:
                    rise_rule, rise_text = True, "rise not checked"
                text = " ".join(f"{c:+d}:{m:.3f}" for c, m in means.items())
                results.append(report(f"{mode}, {wo.output_name(*spec)}: mean chance by change per 3 h {text}; "
                                      f"-4 hPa >= steady for {most:.0%}; {rise_text}",
                                      grows_with_fall and most >= MOST and rise_rule))

    for group in ("precipitation", "storm"):
        for spec in CHECKED[group]:
            steady = with_changes(base, features, 0)
            low, high = steady.copy(), steady.copy()
            low[:, features.index("pressure_from_standard")] = 998 - 1013
            high[:, features.index("pressure_from_standard")] = 1028 - 1013
            low_chance, high_chance = chance(model, group, spec, low).mean(), chance(model, group, spec, high).mean()
            results.append(report(f"steady {wo.output_name(*spec)}: 998 hPa {low_chance:.3f} vs 1028 hPa {high_chance:.3f}",
                                  low_chance >= high_chance - 1e-4))

    for mode, inputs in (("with pressure", with_changes(base, features, 0)),
                         ("clouds only", without_pressure(base, features))):
        for group, cloud in (("thunder", "cumulonimbus"), ("storm", "cumulonimbus"), ("precipitation", "nimbostratus")):
            spec = CHECKED[group][0]
            clear = chance(model, group, spec, with_sky(inputs, features, ["clear"])).mean()
            clouded = chance(model, group, spec, with_sky(inputs, features, [cloud])).mean()
            results.append(report(f"{mode}, {wo.output_name(*spec)}: clear {clear:.3f} vs {cloud} {clouded:.3f}",
                                  clouded > clear))

    print(f"\n{sum(results)} of {len(results)} checks passed")
    return all(results)
