"""
The training samples of the weather network: for every few hours of every station, the features the app computes
(WeatherModel.getFeatures) and what happened afterward, plus copies as a phone would record them (a short or patchy
history, reading noise, a calibration offset and pressure jumps) and copies with only a logged sky and no pressure.
"""
import bisect
import math
from datetime import datetime, timedelta

import numpy as np

from scripts import weather_climate, weather_stations
from scripts.weather_network import CLOUD_TYPES, DIFFERENCE_HOURS, LOGGED_SKY_WINDOWS, CONDITIONS
from scripts.weather_stations import Weather

STANDARD_PRESSURE_HPA = 1013
MINIMUM_CHANGE_HOURS = 2
# WHY: Consecutive hours are nearly identical, so every third hour keeps the fit fast without losing information
SAMPLE_HOURS = 3
OBSERVED_SKY_SHARE = 0.3
NO_PRESSURE_SHARE = 0.5
NO_PRESSURE_SKY_SHARE = 0.6
HISTORY_HOURS = 48
PARTIAL_HISTORY_HOURS = [3, 4, 6, 9, 12, 18, 24, 36, 48]
PARTIAL_HISTORY_MISSING = [0, 0, 0.2, 0.4, 0.6]
READING_NOISE_HPA = 0.15
CALIBRATION_OFFSET_HPA = 1.5
MAX_CALIBRATION_OFFSET_HPA = 4
JUMP_CHANCE = 0.2
JUMP_HPA = (0.5, 2)
SOUTHERN_SEASON_OFFSET_DAYS = 182.5
DAYS_PER_YEAR = 365.25
# WHY: Hurricane event stations repeat the site of a normal station, so they must be held out together
SITES = {"MSY_IDA_2021": "MSY"}


def tide(t, latitude, longitude):
    """Must match Sol's Meteorology.getPressureTide"""
    ut = t.timestamp() / 3600 * 15
    local = ut + longitude
    c, s = math.cos(math.radians(latitude)), math.sin(math.radians(latitude))
    sin = lambda degrees: math.sin(math.radians(degrees))
    return (1.16 * c ** 3 * sin(2 * local + 158) + 0.085 * (3 * s * s - 1) / 2 * sin(2 * ut + 118)
            + 0.593 * c ** 3 * sin(local + 12))


def majority(values):
    values = [v for v in values if v is not None]
    return (sum(values) * 2 > len(values)) if values else None


def mostly_frozen(wet, frozen):
    """Whether most precipitation reports are snow or ice, or None when there are none"""
    return majority([f for w, f in zip(wet, frozen) if w] or [None])


def load_rows(options, stations=None):
    rows = []
    for station in stations or weather_stations.load_stations():
        sid, latitude, longitude = station["id"], station["latitude"], station["longitude"]
        observations = weather_stations.load_observations(sid)
        monthly_temperature = weather_climate.monthly_temperature_ranges(latitude, longitude)
        precipitation = dict(enumerate(weather_climate.monthly_precipitation_mm(latitude, longitude), 1))
        daily_temperatures = {}
        for year in sorted({int(o["time"][:4]) for o in observations}):
            daily_temperatures.update(
                weather_climate.daily_temperature_ranges(monthly_temperature, station["elevation_m"], year))
        annual_precipitation = sum(precipitation.values())
        daily_climate = daily_wind_and_cloud(latitude, longitude, observations)
        times, wet, frozen, storm, windy, thunder, clear, overcast = [], [], [], [], [], [], [], []
        hourly = {}
        for o in observations:
            t = datetime.fromisoformat(o["time"].replace("Z", "+00:00"))
            weather = Weather(o)
            times.append(t)
            wet.append(weather.wet)
            thunder.append(weather.thunder)
            frozen.append(weather.snow)
            storm.append(weather.storm)
            windy.append(weather.windy)
            clear.append(weather.clear)
            overcast.append(weather.overcast)
            if o["pressure_hpa"]:
                hourly[round(t.timestamp() / 3600)] = (t, float(o["pressure_hpa"]) - tide(t, latitude, longitude))

        sky_reports = [(t, o["sky_cover"], set(o["cloud_types"].split())) for t, o in zip(times, observations)
                       if o["sky_cover"] or o["cloud_types"]]
        sky_times = [t for t, _, _ in sky_reports]
        events = (("precipitation", wet), ("storm", storm), ("wind", windy))
        skies = (("clear", clear), ("overcast", overcast))
        keys = sorted(hourly)
        last = times[-1]
        for k in keys:
            t = hourly[k][0]
            if k - keys[0] < 24 or t + timedelta(hours=24) > last or t.hour % SAMPLE_HOURS != 0:
                continue
            history = np.array([hourly[k - h][1] if (k - h) in hourly else np.nan for h in range(HISTORY_HOURS + 1)])
            if not has_old_enough_reading(history):
                continue
            i0 = bisect.bisect_left(times, t)
            i3, i12, i24 = (bisect.bisect_right(times, t + timedelta(hours=h)) for h in (3, 12, 24))
            low, high = daily_temperatures[t.date()]
            wind_east, wind_north, cloud = daily_climate[t.date()]
            rows.append(dict(
                station=sid, t=t, history=history, latitude=latitude, day_of_year=t.timetuple().tm_yday,
                low=float(low), high=float(high), precipitation_mm=float(precipitation[t.month]),
                annual_precipitation_mm=float(annual_precipitation),
                wind_east=float(wind_east), wind_north=float(wind_north),
                cloud=float(cloud),
                solar_hour=(t.hour + t.minute / 60 + longitude / 15) % 24,
                **{f"{window}_sky": logged_sky(sky_reports, sky_times, t, *hours)
                   for window, hours in LOGGED_SKY_WINDOWS.items()},
                **{f"{name}_{window}": label for name, flags in events
                   for window, label in event_windows(any(flags[i0:i3]), any(flags[i3:i12])).items()},
                **{f"{name}_next_3h": majority(flags[i0:i3]) for name, flags in skies},
                thunderstorm_next_12h=any(thunder[i0:i12]), precipitation_12h_to_24h=any(wet[i12:i24]),
                clear_12h_to_24h=majority(clear[i12:i24]), overcast_12h_to_24h=majority(overcast[i12:i24]),
                snow_next_12h=mostly_frozen(wet[i0:i12], frozen[i0:i12]),
                snow_12h_to_24h=mostly_frozen(wet[i12:i24], frozen[i12:i24]),
            ))
    return rows


def daily_wind_and_cloud(latitude, longitude, observations):
    """Every date of the years of the observations mapped to the (east wind, north wind, cloud cover)"""
    monthly = np.column_stack([weather_climate.monthly_wind(latitude, longitude),
                               weather_climate.monthly_cloud(latitude, longitude)])
    daily = {}
    for year in sorted({int(o["time"][:4]) for o in observations}):
        daily.update(weather_climate.daily_values(monthly, year))
    return daily


def event_windows(soon, later):
    return {"next_3h_only": soon and not later, "next_3h_and_3h_to_12h": soon and later,
            "3h_to_12h_only": later and not soon}


def logged_sky(reports, report_times, t, newest_hours, oldest_hours):
    """What a user could log from the reports at least newest_hours and less than oldest_hours before t, as (whether a
    report was clear, every cloud type), or None. A cloudy report without cloud types can't be logged, so it is left
    out."""
    start = bisect.bisect_right(report_times, t - timedelta(hours=oldest_hours))
    end = bisect.bisect_right(report_times, t - timedelta(hours=newest_hours))
    window = reports[start:end]
    is_clear = any(cover in weather_stations.CLEAR_SKY_COVERS for _, cover, _ in window)
    types = set().union(*(types for _, _, types in window))
    return (is_clear, types) if is_clear or types else None


def has_old_enough_reading(history):
    return not np.all(np.isnan(history[MINIMUM_CHANGE_HOURS:]))


def history_hours(histories):
    """Must match WeatherModel.getHistoryHours: the age of the oldest reading"""
    return np.array([np.flatnonzero(~np.isnan(history)).max() for history in histories], float)


def pressure_differences(histories):
    """Must match WeatherModel.getPressureDifference"""
    ages = np.arange(histories.shape[1], dtype=float)
    differences = np.zeros((len(histories), len(DIFFERENCE_HOURS)))
    for i, history in enumerate(histories):
        present = ~np.isnan(history)
        differences[i] = history[0] - np.interp(DIFFERENCE_HOURS, ages[present], history[present])
    return differences


def partial_histories(histories, rng):
    """Each history cut to a random length and with a random share of readings missing, as the app might record it"""
    ages = np.arange(histories.shape[1])
    hours = rng.choice(PARTIAL_HISTORY_HOURS, len(histories))
    missing = rng.choice(PARTIAL_HISTORY_MISSING, len(histories))
    removed = (ages[None, :] > hours[:, None]) | (rng.random(histories.shape) < missing[:, None])
    removed[:, 0] = False
    partial = np.where(removed, np.nan, histories)
    return partial, np.array([has_old_enough_reading(h) for h in partial])


def perturbed_histories(histories, rng):
    """Each history as a phone might record it: reading noise, a sea level calibration offset and sometimes a jump in
    pressure, such as from a missed elevation change"""
    count = len(histories)
    noise = rng.normal(0, READING_NOISE_HPA, histories.shape)
    offset = np.clip(rng.normal(0, CALIBRATION_OFFSET_HPA, count), -MAX_CALIBRATION_OFFSET_HPA, MAX_CALIBRATION_OFFSET_HPA)
    jump = (rng.random(count) < JUMP_CHANCE) * rng.uniform(*JUMP_HPA, count) * rng.choice([-1, 1], count)
    jump_age = rng.integers(1, histories.shape[1], count)
    ages = np.arange(histories.shape[1])
    step = np.where(ages[None, :] >= jump_age[:, None], jump[:, None], 0)
    return histories + noise + offset[:, None] + step


def observed_skies(rows):
    """For each window in LOGGED_SKY_WINDOWS: whether a clear sky was seen and whether each of CLOUD_TYPES was seen"""
    skies = {}
    for window in LOGGED_SKY_WINDOWS:
        logged = [r[f"{window}_sky"] for r in rows]
        clear = np.array([sky is not None and sky[0] for sky in logged], bool)
        types = np.array([[sky is not None and name in sky[1] for name in CLOUD_TYPES] for sky in logged], bool)
        skies[window] = (clear, types)
    return skies


def no_skies(count):
    return {window: (np.zeros(count, bool), np.zeros((count, len(CLOUD_TYPES)), bool)) for window in LOGGED_SKY_WINDOWS}


def subset_skies(skies, mask):
    return {window: (clear[mask], types[mask]) for window, (clear, types) in skies.items()}


def has_logged_sky(skies):
    return np.any([clear | types.any(1) for clear, types in skies.values()], axis=0)


def without_pressure(rows, histories, skies, rng, options):
    """Copies of rows with a logged sky but no pressure history, as when the user only logs clouds. Each keeps at least
    one of its logged windows."""
    chosen = has_logged_sky(skies) & (rng.random(len(rows)) < NO_PRESSURE_SHARE)
    shown = hide_skies(subset_skies(skies, chosen), rng, NO_PRESSURE_SKY_SHARE)
    kept = has_logged_sky(shown)
    indices = np.flatnonzero(chosen)[kept]
    terms = features([rows[i] for i in indices], histories[indices], subset_skies(shown, kept), options,
                     has_pressure=False)
    return np.column_stack([terms[n] for n in options.features]), indices


def hide_skies(skies, rng, share=OBSERVED_SKY_SHARE):
    """Each window is shown on its own, as a user might log the sky once or several times"""
    hidden = {}
    for window, (clear, types) in skies.items():
        shown = rng.random(len(clear)) < share
        hidden[window] = (clear & shown, types & shown[:, None])
    return hidden


def features(rows, histories, skies, options, has_pressure=True):
    """Must match WeatherModel.getFeatures. Without pressure, the pressure features are 0."""
    column = lambda name: np.array([r[name] for r in rows], float)
    solar_hour = column("solar_hour")
    latitude = column("latitude")
    season = 2 * np.pi * (column("day_of_year") + np.where(latitude < 0, SOUTHERN_SEASON_OFFSET_DAYS, 0)) / DAYS_PER_YEAR
    differences = pressure_differences(histories) * has_pressure
    return {
        "pressure_from_standard": (histories[:, 0] - STANDARD_PRESSURE_HPA) * has_pressure,
        **{f"pressure_difference_{h}h": differences[:, i] for i, h in enumerate(DIFFERENCE_HOURS)},
        "has_pressure": np.full(len(rows), float(has_pressure)),
        "pressure_history_hours": history_hours(histories) * has_pressure,
        "solar_hour_sine": np.sin(2 * np.pi * solar_hour / 24),
        "solar_hour_cosine": np.cos(2 * np.pi * solar_hour / 24),
        "season_sine": np.sin(season),
        "season_cosine": np.cos(season),
        "absolute_latitude": np.abs(latitude),
        "low_temperature": column("low"),
        "high_temperature": column("high"),
        "log_monthly_precipitation": np.log1p(column("precipitation_mm")),
        "log_annual_precipitation": np.log1p(column("annual_precipitation_mm")),
        "prevailing_wind_east": column("wind_east"),
        "prevailing_wind_north": column("wind_north"),
        "cloud_cover": column("cloud"),
        **{f"{window}_clear": clear.astype(float) for window, (clear, _) in skies.items()},
        **{f"{window}_{name.lower()}": types[:, i].astype(float)
           for window, (_, types) in skies.items() for i, name in enumerate(CLOUD_TYPES)},
    }


def labels(rows):
    """The label of each of CONDITIONS, and whether it is known"""
    known = np.column_stack([[r[c] is not None for r in rows] for c in CONDITIONS])
    Y = np.column_stack([[bool(r[c]) for r in rows] for c in CONDITIONS]).astype(float)
    return Y, known
