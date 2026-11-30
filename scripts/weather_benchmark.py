"""
Scores the weather forecast of the app (WeatherForecastBenchmarkTest) in Python: for every hour of every station, the
forecast the app would make from the station's pressure readings (smoothed, with the tide removed, as WeatherForecaster
does) is compared with what the station reported afterward.
"""
import math
from dataclasses import dataclass, field
from datetime import datetime, timezone

import numpy as np

from scripts import weather_climate, weather_stations
from scripts.weather_features import (SOUTHERN_SEASON_OFFSET_DAYS, DAYS_PER_YEAR, STANDARD_PRESSURE_HPA, tide,
                                     daily_wind_and_cloud)
from scripts.weather_network import DIFFERENCE_HOURS, CONDITIONS, CLOUD_TYPES, LOGGED_SKY_WINDOWS
from scripts.weather_stations import Weather

ALL = "ALL"
SECONDS_PER_HOUR = 3600
WARM_UP_HOURS = 24
HISTORY_HOURS = 48
SOON_HOURS = 3
EVENT_HOURS = 12
LATER_START_HOURS = 12
LATER_END_HOURS = 24
MINIMUM_HISTORY_SECONDS = 10 * 60
MINIMUM_MODEL_HISTORY_HOURS = 2
MISSING_FRACTION = 0.4
EVENTS = ("precipitation", "storm", "wind")
SKIES = ("clear", "overcast")
SHORT_HISTORY_CONDITIONS = [
    "precipitation_soon", "precipitation_later", "storm_soon", "storm_later", "wind_soon", "wind_later", "thunderstorm",
    "clear_soon", "overcast_soon", "precipitation_12h_to_24h"]
SHORT_HISTORY_SCENARIOS = [(f"{hours} h", hours, 0.0) for hours in (3, 6, 12, 48)] + [
    (f"{hours} h, 40% missing", hours, MISSING_FRACTION) for hours in (6, 48)]
SMOOTHING = 0.5
TARGET_NOISE = 0.1
MINIMUM_SPAN_HOURS = 1.0
MAXIMUM_SPAN_HOURS = 4.0
SPAN_STEP_HOURS = 0.5
SPAN_FRACTION = 0.25
MAX_SMOOTHING_FACTOR = 4.0
MINIMUM_SPAN_SIZE = 10
NOISE_SAMPLE_SIZE = 200
ROBUSTNESS_ITERATIONS = 1
ACCURACY = np.float32(1e-12)
EPSILON = np.float32(1e-5)
RESOLUTION = np.float32(np.finfo(np.float32).eps)
MILLIS_PER_HOUR = np.float32(3_600_000)


def java_hash(text):
    value = 0
    for character in text:
        value = (value * 31 + ord(character)) & 0xFFFFFFFF
    return value - (1 << 32) if value >= 1 << 31 else value


class KotlinRandom:
    """kotlin.random.Random(seed), the xorwow generator, for the readings the missing history scenarios drop"""

    def __init__(self, seed):
        self.x, self.y, self.z, self.w = seed, seed >> 31, 0, 0
        self.v = ~seed
        self.addend = self._int((seed << 10) ^ ((seed >> 31) % (1 << 32) >> 4))
        for _ in range(64):
            self.next_int()

    @staticmethod
    def _int(value):
        value &= 0xFFFFFFFF
        return value - (1 << 32) if value >= 1 << 31 else value

    def next_int(self):
        u32 = lambda value: value & 0xFFFFFFFF
        t = u32(self.x)
        t ^= t >> 2
        self.x, self.y, self.z = self.y, self.z, self.w
        v0 = u32(self.v)
        self.w = v0
        t = u32((t ^ u32(t << 1)) ^ v0 ^ u32(v0 << 4))
        self.v = self._int(t)
        self.addend = self._int(self.addend + 362437)
        return self._int(t + self.addend)

    def next_float(self):
        return ((self.next_int() & 0xFFFFFFFF) >> 8) / float(1 << 24)


def tricube(x):
    a = 1 - x * x * x
    return np.where(x >= 1.0, 0.0, a * a * a)


def estimate_noise(xs, ys):
    """Statistics.estimateNoise"""
    if len(xs) < 3:
        return np.float32(0)
    with np.errstate(all="ignore"):
        w = (xs[1:-1] - xs[:-2]) / (xs[2:] - xs[:-2])
        expected = ys[:-2] + (ys[2:] - ys[:-2]) * w
        deviations = np.abs(ys[1:-1] - expected) / np.sqrt(1 + w * w + (1 - w) * (1 - w))
        return np.float32(math.sqrt(math.pi / 2)) * np.float32(np.mean(deviations.astype(np.float64)))


def smoothed_noise(xs, noise, span):
    """LoessFilter2D.getSmoothedNoise: the noise left by a tricube weighted regression over the span"""
    sampled = np.arange(0, len(xs), max(1, len(xs) // NOISE_SAMPLE_SIZE))
    distance = np.abs(xs[None, :] - xs[sampled][:, None])
    weights = np.where(distance < span, tricube(distance.astype(np.float64) / float(span)), 0.0)
    with np.errstate(all="ignore"):
        return np.float32(np.mean(float(noise) * np.sqrt((weights ** 2).sum(1)) / weights.sum(1)))


def span_for_noise(xs, noise, target, minimum, maximum, step):
    span = minimum
    with np.errstate(all="ignore"):
        while span < maximum and smoothed_noise(xs, noise, span) > target:
            span = min(np.float32(span + step), maximum)
    return span


def normalize(values, minimum, maximum):
    span = maximum - minimum
    if abs(span) < EPSILON:
        return np.zeros_like(values)
    return (values - minimum) / span


def select_windows(xs, size, limit):
    """LoessFilter2D.selectWindow for every point: the half open index range [start, end) of its span"""
    n = len(xs)
    start = np.arange(n)
    end = np.arange(n)
    last = np.arange(n)
    for _ in range(size):
        d_start = np.where(start > 0, np.abs(xs[start] - xs), np.float32(np.inf))
        d_end = np.where(end < n, np.abs(xs[np.minimum(end, n - 1)] - xs), np.float32(np.inf))
        active = ((end - start) < size) & (np.minimum(d_start, d_end) < limit)
        if not active.any():
            break
        grow_start = active & (d_start <= d_end)
        start = start - grow_start
        end = end + (active & ~grow_start)
    return start, end


def loess_pass(xs, ys, start, end, robustness, max_distance, result, residuals):
    count = end - start
    width = count.max()
    index = np.minimum(start[:, None] + np.arange(width)[None, :], len(xs) - 1)
    inside = np.arange(width)[None, :] < count[:, None]
    dx = xs[index].astype(np.float64) - xs.astype(np.float64)[:, None]
    uniform = abs(max_distance) < EPSILON
    if uniform:
        weight = np.where(inside, 1.0, 0.0)
    else:
        weight = np.where(inside, tricube(np.abs(dx) * (1.0 / float(max_distance))) * robustness[index].astype(np.float64), 0.0)
    wx = weight * dx
    sum_weights, sum_x = weight.sum(1), wx.sum(1)
    sum_x_squared, sum_y = (wx * dx).sum(1), (weight * ys[index].astype(np.float64)).sum(1)
    sum_xy = (wx * ys[index].astype(np.float64)).sum(1)
    with np.errstate(all="ignore"):
        mean_x, mean_y = sum_x / sum_weights, sum_y / sum_weights
        variance = sum_x_squared / sum_weights - mean_x * mean_x
        can_fit = (variance > 0) & (np.sqrt(variance) >= float(ACCURACY))
        if not uniform:
            can_fit &= variance >= 1e-5 * float(max_distance) * float(max_distance)
        slope = np.where(can_fit, (sum_xy / sum_weights - mean_x * mean_y) / variance, 0.0)
        prediction = (mean_y - slope * mean_x).astype(np.float32)
    updated = (count >= 2) & (sum_weights > 0)
    result[updated] = prediction[updated]
    residuals[updated] = np.abs(ys[updated] - prediction[updated])


def loess_filter(xs, ys, smoothness, max_span_distance):
    """LoessFilter2D(smoothness, 1, minimumSpanSize = 10, maximumSpanDistance).filter for points in order of x"""
    n = len(xs)
    if n < 3:
        return ys
    min_x, max_x, min_y, max_y = xs.min(), xs.max(), ys.min(), ys.max()
    nx, ny = normalize(xs, min_x, max_x), normalize(ys, min_y, max_y)
    size = max(int(math.floor(np.float32(smoothness) * np.float32(n))), MINIMUM_SPAN_SIZE)
    range_x = max_x - min_x
    max_distance = np.float32(0) if abs(range_x) < EPSILON else np.float32(abs(max_span_distance / range_x))
    limit = np.float32(np.inf) if abs(max_distance) < EPSILON else max_distance
    start, end = select_windows(nx, size, limit)
    result, residuals = ny.copy(), np.zeros(n, np.float32)
    robustness = np.ones(n, np.float32)
    for iteration in range(ROBUSTNESS_ITERATIONS + 1):
        loess_pass(nx, ny, start, end, robustness, max_distance, result, residuals)
        if iteration == ROBUSTNESS_ITERATIONS:
            break
        sorted_residuals = np.sort(residuals)
        median = sorted_residuals[int(np.float32(n - 1) * np.float32(0.5))]
        if sorted_residuals[-1] <= max(ACCURACY, RESOLUTION):
            break
        scale = np.float32(6) * max(median, RESOLUTION)
        a = residuals / scale
        robustness = np.where(a >= 1, np.float32(0), (1 - a * a) * (1 - a * a)).astype(np.float32)
    return (min_y + (max_y - min_y) * result).astype(np.float32)


def smooth_pressures(seconds, pressures):
    """LoessSeaLevelCalibrationStrategy: the readings smoothed by the amount their noise calls for"""
    if len(seconds) < 3:
        return pressures
    xs = ((seconds - seconds[0]) * 1000).astype(np.float32) / MILLIS_PER_HOUR
    factor = np.float32(MAX_SMOOTHING_FACTOR ** (2 * min(SMOOTHING, 1) - 1))
    span = span_for_noise(xs, estimate_noise(xs, pressures), np.float32(TARGET_NOISE) / factor,
                          np.float32(MINIMUM_SPAN_HOURS) * factor, np.float32(MAXIMUM_SPAN_HOURS) * factor,
                          np.float32(SPAN_STEP_HOURS) * factor)
    smoothness = min(np.float32(SPAN_FRACTION) * factor, np.float32(1))
    return loess_filter(xs, pressures, smoothness, span)


def first_at_or_after(times, time):
    """The index of the first time at or after the time, as the benchmark's binary search finds it (any of the equal
    times when there are several)"""
    low, high = 0, len(times) - 1
    while low <= high:
        middle = (low + high) >> 1
        if times[middle] < time:
            low = middle + 1
        elif times[middle] > time:
            high = middle - 1
        else:
            return middle
    return low


def first_after(times, time):
    index = first_at_or_after(times, time)
    while index < len(times) and times[index] == time:
        index += 1
    return index


def pressure_differences(seconds, pressures):
    """WeatherModel.getPressureDifference for each of DIFFERENCE_HOURS"""
    current = pressures[-1]
    differences = []
    for hours in DIFFERENCE_HOURS:
        target = seconds[-1] - hours * SECONDS_PER_HOUR
        next_index = int(np.searchsorted(seconds, target, side="left"))
        if next_index <= 0:
            past = pressures[0]
        else:
            span = np.float32((seconds[next_index] - seconds[next_index - 1]) * 1000)
            fraction = np.float32((target - seconds[next_index - 1]) * 1000) / span
            past = pressures[next_index - 1] + (pressures[next_index] - pressures[next_index - 1]) * fraction
        differences.append(current - past)
    return differences


@dataclass
class Contingency:
    hits: int = 0
    false_alarms: int = 0
    misses: int = 0
    correct_negatives: int = 0

    def add(self, predicted, observed):
        if predicted and observed:
            self.hits += 1
        elif predicted:
            self.false_alarms += 1
        elif observed:
            self.misses += 1
        else:
            self.correct_negatives += 1

    def __add__(self, other):
        return Contingency(self.hits + other.hits, self.false_alarms + other.false_alarms, self.misses + other.misses,
                           self.correct_negatives + other.correct_negatives)

    @property
    def total(self):
        return self.hits + self.false_alarms + self.misses + self.correct_negatives

    @staticmethod
    def ratio(numerator, denominator):
        return 0.0 if denominator == 0 else numerator / denominator

    def metrics(self, prefix):
        total = float(self.total)
        expected = (float(self.hits + self.misses) * (self.hits + self.false_alarms)
                    + float(self.misses + self.correct_negatives) * (self.false_alarms + self.correct_negatives)) / total \
            if total else math.nan
        divide = lambda a, b: a / b if b else math.nan
        return {
            f"{prefix}_pod": self.ratio(self.hits, self.hits + self.misses),
            f"{prefix}_far": self.ratio(self.false_alarms, self.hits + self.false_alarms),
            f"{prefix}_csi": self.ratio(self.hits, self.hits + self.misses + self.false_alarms),
            f"{prefix}_hss": 0.0 if total == expected else divide(self.hits + self.correct_negatives - expected,
                                                                   total - expected),
            f"{prefix}_predicted_rate": divide(self.hits + self.false_alarms, total),
            f"{prefix}_observed_rate": divide(self.hits + self.misses, total),
        }

    def accuracy(self):
        return self.ratio(self.hits + self.correct_negatives, self.total)


PRECIPITATION_TYPE = "precipitation_type"


@dataclass
class StationScore:
    station: str
    conditions: dict = field(default_factory=dict)

    def add(self, name, predicted, observed):
        self.conditions.setdefault(name, Contingency()).add(predicted, observed)

    def __add__(self, other):
        combined = StationScore(ALL)
        for name in dict.fromkeys(list(self.conditions) + list(other.conditions)):
            combined.conditions[name] = self.conditions.get(name, Contingency()) + other.conditions.get(name, Contingency())
        return combined

    def metrics(self):
        metrics = {}
        for name, contingency in self.conditions.items():
            if name != PRECIPITATION_TYPE:
                metrics.update(contingency.metrics(name))
        type_scores = self.conditions.get(PRECIPITATION_TYPE, Contingency())
        metrics["snow_vs_rain_accuracy"] = type_scores.accuracy()
        metrics["snow_vs_rain_cases"] = float(type_scores.total)
        return metrics


class Station:
    """A station's observations as arrays, with what each one reported"""

    def __init__(self, info, observations):
        self.info = info
        self.id = info["id"]
        self.observations = observations
        self.seconds = np.array([_epoch_seconds(o["time"]) for o in observations], np.int64)
        self.pressure = np.array([float(o["pressure_hpa"]) if o["pressure_hpa"] else np.nan for o in observations],
                                 np.float32)
        weather = [Weather(o) for o in observations]
        flag = lambda name: np.array([getattr(w, name) for w in weather], bool)
        self.wet, self.snow, self.thunder = flag("wet"), flag("snow"), flag("thunder")
        self.events = {"precipitation": self.wet, "storm": flag("storm"), "wind": flag("windy")}
        reported = np.array([o["sky_cover"] != "" for o in observations], bool)
        self.sky_reported = reported
        self.skies = {"clear": np.array([bool(w.clear) for w in weather], bool),
                      "overcast": np.array([bool(w.overcast) for w in weather], bool)}
        self.prefix = {
            **{name: prefix_sums(flags) for name, flags in self.events.items()},
            "thunder": prefix_sums(self.thunder),
            "reported": prefix_sums(self.sky_reported),
            **{name: prefix_sums(flags & self.sky_reported) for name, flags in self.skies.items()},
        }
        self.times = self.seconds.tolist()


def _epoch_seconds(text):
    return int(datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp())


def prefix_sums(flags):
    return np.concatenate([[0], np.cumsum(flags, dtype=np.int64)])


def any_between(prefix, start, end):
    return prefix[end] - prefix[start] > 0


class Forecaster:
    """The forecast the app makes (WeatherForecaster with WeatherModel) from pressure readings"""

    def __init__(self, network, station):
        self.network = network
        self.station = station
        info = station.info
        self.latitude, self.longitude = weather_climate.coordinate(info["latitude"], info["longitude"])
        monthly = weather_climate.monthly_temperature_ranges(self.latitude, self.longitude)
        self.monthly_temperature = monthly
        self.precipitation = weather_climate.monthly_precipitation_mm(self.latitude, self.longitude)
        self.annual_precipitation = np.float32(self.precipitation.sum(dtype=np.float64))
        self.daily = {}
        for year in sorted({int(o["time"][:4]) for o in station.observations}):
            self.daily.update(weather_climate.daily_temperature_ranges(monthly, info["elevation_m"], year))
        self.daily_climate = daily_wind_and_cloud(self.latitude, self.longitude, station.observations)

    def features(self, seconds, readings):
        """The values of every network feature for the readings (oldest first), or None when there is too little
        pressure history for the model"""
        now = datetime.fromtimestamp(seconds[-1], timezone.utc)
        smoothed = smooth_pressures(seconds, readings)
        tides = np.array([tide(datetime.fromtimestamp(s, timezone.utc), self.latitude, self.longitude)
                          for s in seconds], np.float32)
        pressures = (smoothed - tides).astype(np.float32)
        if seconds[-1] - seconds[0] < MINIMUM_HISTORY_SECONDS:
            return None
        history_hours = np.float32((seconds[-1] - seconds[0]) * 1000) / MILLIS_PER_HOUR
        if history_hours < MINIMUM_MODEL_HISTORY_HOURS:
            return None
        values = {"pressure_from_standard": pressures[-1] - np.float32(STANDARD_PRESSURE_HPA), "has_pressure": 1.0,
                  "pressure_history_hours": history_hours}
        for hours, difference in zip(DIFFERENCE_HOURS, pressure_differences(seconds, pressures)):
            values[f"pressure_difference_{hours}h"] = difference

        solar_hour = (np.float32(now.hour) + np.float32(now.minute) / np.float32(60)
                      + np.float32(self.longitude) / np.float32(15)) % np.float32(24)
        solar_hour = (solar_hour + np.float32(24)) % np.float32(24)
        season_day = np.float32(now.timetuple().tm_yday) + (np.float32(SOUTHERN_SEASON_OFFSET_DAYS)
                                                           if self.latitude < 0 else np.float32(0))
        season = np.float32(2 * math.pi) * season_day / np.float32(DAYS_PER_YEAR)
        low, high = self.daily[now.date()]
        wind_east, wind_north, cloud = self.daily_climate[now.date()]
        values.update({
            "solar_hour_sine": np.sin(np.float32(2 * math.pi) * solar_hour / np.float32(24)),
            "solar_hour_cosine": np.cos(np.float32(2 * math.pi) * solar_hour / np.float32(24)),
            "season_sine": np.sin(season), "season_cosine": np.cos(season),
            "absolute_latitude": abs(self.latitude),
            "low_temperature": low, "high_temperature": high,
            "log_monthly_precipitation": np.log(np.float32(1) + self.precipitation[now.month - 1]),
            "log_annual_precipitation": np.log(np.float32(1) + self.annual_precipitation),
            "prevailing_wind_east": wind_east, "prevailing_wind_north": wind_north,
            "cloud_cover": cloud,
        })
        for window in LOGGED_SKY_WINDOWS:
            for name in ["clear"] + [t.lower() for t in CLOUD_TYPES]:
                values[f"{window}_{name}"] = 0.0
        return values

    def predict(self, features):
        """The probability of each of CONDITIONS for each of the feature dictionaries"""
        X = np.array([[f[name] for name in self.network.features] for f in features], np.float32)
        return self.network.predict(X, np.float32)


def mostly(station, sky, start, end):
    """Whether most of the reports with a sky in the window were the sky, or None when none reported one"""
    reported = station.prefix["reported"][end] - station.prefix["reported"][start]
    if reported == 0:
        return None
    return (station.prefix[sky][end] - station.prefix[sky][start]) * 2 > reported


class Predictions:
    """What the app forecasts, from the probabilities of each forecast at medium sensitivity"""

    def __init__(self, network, probabilities):
        threshold = lambda name: np.float32(network.thresholds[name]["medium"])
        p = lambda name: probabilities[:, CONDITIONS.index(name)]
        chance = lambda *names: sum(p(n).astype(np.float64) for n in names).astype(np.float32)
        self.soon, self.later = {}, {}
        for event in EVENTS:
            self.soon[event] = chance(f"{event}_next_3h_only", f"{event}_next_3h_and_3h_to_12h") >= threshold(f"{event}_next_3h")
            self.later[event] = chance(f"{event}_next_3h_and_3h_to_12h", f"{event}_3h_to_12h_only") >= threshold(f"{event}_3h_to_12h")
        self.thunderstorm = p("thunderstorm_next_12h") >= threshold("thunderstorm_next_12h")
        self.precipitation_12h_to_24h = p("precipitation_12h_to_24h") >= threshold("precipitation_12h_to_24h")
        self.snow = p("snow_next_12h") >= threshold("snow_next_12h")
        precipitation = self.soon["precipitation"] | self.later["precipitation"]
        self.has_snow = precipitation & self.snow
        self.has_rain = precipitation & ~self.snow
        self.sky_soon = self.sky(p("clear_next_3h"), p("overcast_next_3h"))
        self.sky_12h_to_24h = self.sky(p("clear_12h_to_24h"), p("overcast_12h_to_24h"))

    @staticmethod
    def sky(clear, overcast):
        """WeatherModel.getSkyCondition: whether the sky is forecast to be clear and whether it is overcast"""
        neither = 1 - clear - overcast
        return (clear > overcast) & (clear > neither), (overcast >= clear) & (overcast > neither)


def score_station(station, network, max_history_hours=HISTORY_HOURS, missing_fraction=0.0):
    score = StationScore(station.id)
    random = KotlinRandom(java_hash(station.id)) if missing_fraction else None
    kept = [i for i in np.flatnonzero(~np.isnan(station.pressure))
            if random is None or random.next_float() >= missing_fraction]
    seconds, pressures = station.seconds[kept], station.pressure[kept]
    start = seconds[0] + WARM_UP_HOURS * SECONDS_PER_HOUR
    end = station.seconds[-1] - LATER_END_HOURS * SECONDS_PER_HOUR
    forecaster = Forecaster(network, station)

    history_start, last_forecast_hour, forecasts = 0, None, []
    for index in range(len(kept)):
        now = int(seconds[index])
        while now - seconds[history_start] > max_history_hours * SECONDS_PER_HOUR:
            history_start += 1
        hour = (now + SECONDS_PER_HOUR // 2) // SECONDS_PER_HOUR
        if now < start or now > end or hour == last_forecast_hour:
            continue
        last_forecast_hour = hour
        with np.errstate(all="ignore"):
            features = forecaster.features(seconds[history_start:index + 1], pressures[history_start:index + 1])
        forecasts.append((now, features))
    if not forecasts:
        return score

    modelled = [i for i, (_, features) in enumerate(forecasts) if features is not None]
    probabilities = np.zeros((len(forecasts), len(CONDITIONS)), np.float32)
    if modelled:
        probabilities[modelled] = forecaster.predict([forecasts[i][1] for i in modelled])
    has_prediction = np.zeros(len(forecasts), bool)
    has_prediction[modelled] = True
    predictions = Predictions(network, probabilities)
    off = lambda flags: flags & has_prediction

    times = station.times
    for row, (now, _) in enumerate(forecasts):
        first = first_at_or_after(times, now)
        after_soon = first_after(times, now + SOON_HOURS * SECONDS_PER_HOUR)
        after_event = first_after(times, now + EVENT_HOURS * SECONDS_PER_HOUR)
        soon, later_event, event_end = (first, after_soon), (after_soon, after_event), after_event
        for name in EVENTS:
            flags = station.prefix[name]
            score.add(f"{name}_soon", off(predictions.soon[name])[row], any_between(flags, *soon))
            score.add(f"{name}_later", off(predictions.later[name])[row], any_between(flags, *later_event))
        score.add("thunderstorm", off(predictions.thunderstorm)[row], any_between(station.prefix["thunder"], first, event_end))
        for position, sky in enumerate(SKIES):
            is_soon = mostly(station, sky, *soon)
            if is_soon is None:
                continue
            score.add(f"{sky}_soon", off(predictions.sky_soon[position])[row], is_soon)
            is_later = mostly(station, sky, *later_event)
            if is_later is not None:
                score.add(f"{sky}_later", False, not is_soon and is_later)
        window = (first_at_or_after(times, now + LATER_START_HOURS * SECONDS_PER_HOUR),
                  first_after(times, now + LATER_END_HOURS * SECONDS_PER_HOUR))
        score.add("precipitation_12h_to_24h", off(predictions.precipitation_12h_to_24h)[row],
                  any_between(station.prefix["precipitation"], *window))
        for position, sky in enumerate(SKIES):
            is_later = mostly(station, sky, *window)
            if is_later is not None:
                score.add(f"{sky}_12h_to_24h", off(predictions.sky_12h_to_24h[position])[row], is_later)
        wet = np.flatnonzero(station.wet[first:event_end])
        if wet.size and (predictions.has_snow[row] or predictions.has_rain[row]) and has_prediction[row]:
            score.add(PRECIPITATION_TYPE, bool(predictions.has_snow[row]), bool(station.snow[first + wet[0]]))
    return score


def station_means(station_results):
    """The mean of each station's skill scores, since pooled scores reward telling rainy places from dry ones"""
    names = dict.fromkeys(name for metrics in station_results.values() for name in metrics if name.endswith("_hss"))
    means = {}
    for name in names:
        values = [metrics[name] for metrics in station_results.values() if name in metrics and not math.isnan(metrics[name])]
        means[f"station_mean_{name}"] = sum(values) / len(values) if values else math.nan
    return means


def results(scores):
    """The metrics of each station and of all of them (ALL)"""
    station_results = {score.station: score.metrics() for score in scores}
    total = scores[0]
    for score in scores[1:]:
        total = total + score
    return {**station_results, ALL: {**total.metrics(), **station_means(station_results)}}


def number(value, places):
    return "NaN" if math.isnan(value) else f"{value:.{places}f}"


def to_csv(station_results):
    lines = [f"{station},{metric},{number(value, 4)}" for station, metrics in station_results.items()
             for metric, value in metrics.items()]
    return "\n".join(["station,metric,value"] + lines) + "\n"


def to_coverage(stations):
    lines = ["## Data coverage\n",
             "Hours with each condition observed, the sea level pressure range, and the fastest 3 hour fall.\n",
             "| Station | Dates | Rain | Snow | Thunder | Wind | Clear | Overcast | Pressure (hPa) | Fastest 3 h fall |",
             "|---|---|---|---|---|---|---|---|---|---|"]
    for station in stations:
        hour_keys = (station.seconds + SECONDS_PER_HOUR // 2) // SECONDS_PER_HOUR
        hours = lambda flags: len(set(hour_keys[flags].tolist()))
        pressured = ~np.isnan(station.pressure)
        by_hour = dict(zip(hour_keys[pressured].tolist(), station.pressure[pressured].tolist()))
        falls = [pressure - by_hour[hour - 3] for hour, pressure in by_hour.items() if hour - 3 in by_hour]
        first, last = station.observations[0]["time"][:10], station.observations[-1]["time"][:10]
        lines.append(
            f"| {station.id} | {first} to {last} | {hours(station.wet & ~station.snow)} | {hours(station.snow)} "
            f"| {hours(station.thunder)} | {hours(station.events['wind'])} | {hours(station.skies['clear'])} | {hours(station.skies['overcast'])} "
            f"| {station.pressure[pressured].min():.0f} to {station.pressure[pressured].max():.0f} "
            f"| {min(falls) if falls else 0.0:.1f} |")
    return "\n".join(lines) + "\n\n"


def to_report(stations, station_results):
    text = "# Weather forecast benchmark\n\n"
    text += "MAE is hPa (lower is better). POD, CSI and HSS are higher is better; FAR is lower is better.\n\n"
    text += to_coverage(stations)
    descriptions = {station.id: station.info["description"] for station in stations}
    for station in [ALL] + [station.id for station in stations]:
        text += f"## {station}: {descriptions.get(station, 'All stations')}\n\n| Metric | Value |\n|---|---|\n"
        for metric, value in station_results[station].items():
            text += f"| {metric} | {number(value, 3)} |\n"
        text += "\n"
    return text


def to_short_history(rows):
    """rows: for each scenario label, the metrics of all stations"""
    text = "# Weather forecast benchmark with short history\n\n"
    text += "Each forecast only sees the given hours of hourly readings. HSS: 1 is perfect, 0 is chance.\n\n"
    text += "| History | " + " | ".join(SHORT_HISTORY_CONDITIONS) + " |\n"
    text += "|---" + "|---" * len(SHORT_HISTORY_CONDITIONS) + "|\n"
    for label, metrics in rows:
        text += f"| {label} | " + " | ".join(number(metrics[f"{name}_hss"], 3) for name in SHORT_HISTORY_CONDITIONS) + " |\n"
    return text


def score_series(args):
    """Scores one station, for multiprocessing"""
    info, network, max_history_hours, missing_fraction = args
    station = Station(info, weather_stations.load_observations(info["id"]))
    return score_station(station, network, max_history_hours, missing_fraction)
