"""
The local climate inputs of the weather model.

The monthly normals come from the full precision climate normals that generate-temperature-model.py,
generate-wind-model.py and generate-cloud-model.py (MERRA-2) and era5.process_precipitation (ERA5) save in images/, which
is what those generators shrink into the app's models. The app_model_* functions read the shrunken models the way the app
does (HistoricMonthlyTemperatureRangeRepo, HistoricMonthlyPrecipitationRepo, HistoricMonthlyWindRepo and
HistoricMonthlyCloudRepo), to measure how far the app sees from the source. The daily values are interpolated as the app
does (MonthlyValueInterpolator), and the temperatures are cooled to the elevation (HistoricTemperatureRepo and
HistoricTemperatureService).
"""
import functools
import math
import os
import warnings
from datetime import date, timedelta

import numpy as np
from PIL import Image

from scripts import load_pixels
from scripts.files import monthly_files
from scripts.weather.paths import ROOT, model_path

NORMALS_START_YEAR = 1991
NORMALS_END_YEAR = 2020

PRECIPITATION_SIZE = (1440, 720)
HARMONICS = 4
DAYS_IN_MONTH = [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
LAPSE_RATE_C_PER_M = 0.0065
ABSOLUTE_ZERO_C = -273.15

# WHY: These are printed by the generate-*-model.py scripts, and must be updated when the models are regenerated (the
# images alone don't hold them)
HARMONIC_MODELS = {
    "T2MMIN": dict(
        folder="temperatures", size=(576, 361), row_degrees=0.5,
        a=[7.501739978937039, 5.413969975824311, 21.138197621731482, 29.566794657662687, 35.62256274775451,
           88.88629055054261, 99.45095993807621, 125.79888140221307, 114.07951390332093],
        b=[18.745699481670854, 29.572524010505866, 7.553063666579181, 2.918301145235703, 4.930826481866384,
           1.2140325705210344, 1.3450998465220136, 0.7235540946324646, 1.282492296914194],
        latitude_trend=[26.221280651958807, -1.0207776340699977, -21.56547273042308, 4.195560445789451,
                        -25.336009333733315],
    ),
    "T2MMAX": dict(
        folder="temperatures", size=(576, 361), row_degrees=0.5,
        a=[7.709349528027072, 5.189169209136491, 20.03953671972627, 28.008160806051006, 33.61514510543693,
           88.22570886867366, 101.28170061607227, 162.36093326747266, 101.82051748444593],
        b=[14.93543791613947, 31.90982674529993, 6.240338423615686, 3.459561824798583, 4.65315517067565,
           1.4013398885726946, 1.2748637199401842, 0.7270233829816135, 1.5395452215317444],
        latitude_trend=[29.28949352280773, 3.2050577284753032, -14.849103847257076, 0.31804828419864367,
                        -31.381918255889566],
    ),
    "U10M": dict(
        folder="wind", size=(576, 361), row_degrees=0.5, harmonics=2,
        a=[8.830189767383372, 18.74504592296077, 48.599807004030495, 57.911395997141945, 66.09320043531076],
        b=[15.535046239609201, 7.836635940304376, 3.157491025389493, 1.9667355765899026, 1.7164484138049347],
        latitude_trend=[-3.94351507445179, -0.7449910372784564, 22.61010043867285, -0.3152435951155389,
                        -19.611798456180136],
    ),
    "V10M": dict(
        folder="wind", size=(576, 361), row_degrees=0.5, harmonics=2,
        a=[10.046955945074934, 17.37363007061447, 39.43779631554618, 64.3080452801269, 85.82256353549502],
        b=[9.671290333402812, 9.459526693563976, 3.6291559227411705, 1.8100459575653072, 1.2609715734211973],
        latitude_trend=[0.8024507259526522, -1.6114732658468338, -4.848274705685561, 2.037540403441758,
                        4.918679120734652],
    ),
    "CLDTOT": dict(
        folder="cloud", size=(576, 361), row_degrees=0.5, harmonics=4,
        a=[340.5708362776878, 341.592301264454, 783.5478620429648, 975.8995904463354, 1035.704631629948,
           2187.601526203568, 1592.7111745638492, 3708.5634627049953, 2575.863117820501],
        b=[0.4531046741092858, 0.3757764902945782, 0.1703694616703181, 0.12255112578471508, 0.10969617122918376,
           0.061316153655449526, 0.10171879455447191, 0.028889521956443745, 0.050348615393731894],
        latitude_trend=[0.5878329714815819, -0.08218876419341098, -0.3594857441676613, 0.07514767448333201,
                        0.6584441778661111],
    ),
}
PRECIPITATION_A = 4.417794704437256
WIND_NAMES = ("U10M", "V10M")
CLOUD_NAME = "CLDTOT"


def red_channel(*path):
    return np.asarray(Image.open(model_path(*path)).convert("RGB"))[:, :, 0].astype(np.float64)


@functools.lru_cache(maxsize=None)
def harmonic_images(name):
    model = HARMONIC_MODELS[name]
    return [(red_channel(model["folder"], f"{name}-{i}.webp") / a - b).astype(np.float32)
            for i, (a, b) in enumerate(zip(model["a"], model["b"]))]


@functools.lru_cache(maxsize=None)
def precipitation_images():
    return [(red_channel("precipitation", f"precipitation-{month}.webp") / PRECIPITATION_A) ** 2
            for month in range(1, 13)]


def normal_paths(name):
    return [os.path.join(ROOT, path) for path in monthly_files(NORMALS_START_YEAR, NORMALS_END_YEAR, name)]


def source_available():
    names = ("T2MMIN", "T2MMAX", "total_precipitation") + WIND_NAMES + (CLOUD_NAME,)
    return all(os.path.exists(path) for name in names for path in normal_paths(name))


@functools.lru_cache(maxsize=None)
def use_source():
    available = source_available()
    if not available:
        warnings.warn("The climate normals in images/ are missing (run generate-temperature-model.py, "
                      "generate-precipitation-model.py, generate-wind-model.py and "
                      "generate-pressure-variability-model.py), reading the app models instead")
    return available


@functools.lru_cache(maxsize=None)
def normals(name):
    return np.array([load_pixels(path) for path in normal_paths(name)], dtype=np.float32)


def coordinate(latitude, longitude):
    """Rounded to 1e-7 degrees, as Sol's Coordinate stores it"""
    return round(latitude * 1e7) / 1e7, round(((longitude + 180) % 360 - 180) * 1e7) / 1e7


def nearest_pixel(image, x, y):
    """The closest pixel that exists, searching outward from the rounded position (NearestInterpolator)"""
    height, width = image.shape
    x_int, y_int = math.floor(x + 0.5), math.floor(y + 0.5)
    for radius in range(max(width, height) + 1):
        best, best_distance = None, math.inf
        for cy in range(y_int - radius, y_int + radius + 1):
            for cx in range(x_int - radius, x_int + radius + 1):
                if max(abs(cx - x_int), abs(cy - y_int)) != radius or not (0 <= cx < width and 0 <= cy < height):
                    continue
                distance = (cx - x) ** 2 + (cy - y) ** 2
                if distance < best_distance:
                    best, best_distance = image[cy, cx], distance
        if best is not None:
            return best
    return 0.0


def bilinear(image, x, y):
    """The value at a pixel position, falling back to the nearest pixel at the edges as the app does"""
    x, y = np.float32(x), np.float32(y)
    height, width = image.shape
    x0, y0 = int(x), int(y)
    if x0 + 1 >= width or y0 + 1 >= height:
        return float(nearest_pixel(image, float(x), float(y)))
    fx, fy = x - np.float32(x0), y - np.float32(y0)
    top = image[y0, x0] * (1 - fx) + image[y0, x0 + 1] * fx
    bottom = image[y0 + 1, x0] * (1 - fx) + image[y0 + 1, x0 + 1] * fx
    return float(top * (1 - fy) + bottom * fy)


def app_model_monthly_harmonic_values(name, latitude, longitude):
    """The value of January to December of a model stored as an annual cycle (HarmonicClimateModel)"""
    model = HARMONIC_MODELS[name]
    latitude, longitude = coordinate(latitude, longitude)
    x = (longitude + 180) / (360 / model["size"][0])
    y = (90 - latitude) / model["row_degrees"]
    sin_latitude = math.sin(math.radians(latitude))
    coefficients = [bilinear(image, x, y) for image in harmonic_images(name)]
    trend = 0.0
    for c in reversed(model["latitude_trend"]):
        trend = trend * sin_latitude + c
    coefficients[0] += trend
    values = []
    for month in range(12):
        angle = 2 * math.pi * month / 12
        value = coefficients[0]
        for h in range(1, model.get("harmonics", HARMONICS) + 1):
            value += coefficients[2 * h - 1] * math.cos(h * angle) + coefficients[2 * h] * math.sin(h * angle)
        values.append(np.float32(value))
    return np.array(values, dtype=np.float32)


def app_model_monthly_temperature_ranges(latitude, longitude):
    """The sea level (low, high) mean daily temperature of January to December, as a 12 x 2 array in C"""
    lows, highs = (app_model_monthly_harmonic_values(name, latitude, longitude) for name in ("T2MMIN", "T2MMAX"))
    return np.column_stack([np.minimum(lows, highs), np.maximum(lows, highs)])


def app_model_monthly_wind(latitude, longitude):
    """The mean (east, north) 10 m wind of January to December, as a 12 x 2 array in m/s"""
    return np.column_stack([app_model_monthly_harmonic_values(name, latitude, longitude) for name in WIND_NAMES])


def app_model_monthly_cloud(latitude, longitude):
    """The mean fraction of the sky covered by cloud (0 to 1) of January to December"""
    return app_model_monthly_harmonic_values(CLOUD_NAME, latitude, longitude)


def app_model_monthly_precipitation_mm(latitude, longitude):
    """The precipitation in January to December in mm"""
    latitude, longitude = coordinate(latitude, longitude)
    x = (longitude + 180) / (360 / PRECIPITATION_SIZE[0])
    y = (90 - latitude) / (180 / PRECIPITATION_SIZE[1])
    column, row = int(np.float32(x)), int(np.float32(y))
    daily = [np.float32(image[row, column]) / np.float32(30) for image in precipitation_images()]
    return np.array([daily[m] * np.float32(DAYS_IN_MONTH[m]) for m in range(12)], dtype=np.float32)


def source_monthly_temperature_ranges(latitude, longitude):
    """The sea level (low, high) mean daily temperature of January to December, as a 12 x 2 array in C"""
    latitude, longitude = coordinate(latitude, longitude)
    lows, highs = (sample_normals(normals(name), latitude, longitude) for name in ("T2MMIN", "T2MMAX"))
    return np.column_stack([np.minimum(lows, highs), np.maximum(lows, highs)])


def sample_normals(images, latitude, longitude):
    """
    Bilinear interpolation of the grid, which has a node at each pole and wraps around the antimeridian
    (generate-temperature-test-data.py)
    """
    _, height, width = images.shape
    row = (90 - latitude) * (height - 1) / 180
    column = (longitude + 180) / 360 * width
    top = min(int(row), height - 2)
    left = int(column) % width
    right = (left + 1) % width
    fy, fx = np.float32(row - top), np.float32(column - math.floor(column))
    upper = images[:, top, left] * (1 - fx) + images[:, top, right] * fx
    lower = images[:, top + 1, left] * (1 - fx) + images[:, top + 1, right] * fx
    return (upper * (1 - fy) + lower * fy).astype(np.float32)


def source_monthly_wind(latitude, longitude):
    """The mean (east, north) 10 m wind of January to December, as a 12 x 2 array in m/s"""
    latitude, longitude = coordinate(latitude, longitude)
    return np.column_stack([sample_normals(normals(name), latitude, longitude) for name in WIND_NAMES])


def source_monthly_cloud(latitude, longitude):
    """The mean fraction of the sky covered by cloud (0 to 1) of January to December"""
    latitude, longitude = coordinate(latitude, longitude)
    return sample_normals(normals(CLOUD_NAME), latitude, longitude)


def source_monthly_precipitation_mm(latitude, longitude):
    """The precipitation in January to December in mm, from the ERA5 daily mean in meters of each month"""
    latitude, longitude = coordinate(latitude, longitude)
    meters_per_day = normals("total_precipitation")
    _, height, width = meters_per_day.shape
    column = min(int(np.float32((longitude + 180) / (360 / width))), width - 1)
    row = min(int(np.float32((90 - latitude) / (180 / height))), height - 1)
    daily_mm = np.maximum(meters_per_day[:, row, column], 0) * np.float32(1000)
    return (daily_mm * np.array(DAYS_IN_MONTH, dtype=np.float32)).astype(np.float32)


def monthly_temperature_ranges(latitude, longitude):
    """The sea level (low, high) mean daily temperature of January to December, as a 12 x 2 array in C"""
    if use_source():
        return source_monthly_temperature_ranges(latitude, longitude)
    return app_model_monthly_temperature_ranges(latitude, longitude)


def monthly_precipitation_mm(latitude, longitude):
    """The precipitation in January to December in mm"""
    if use_source():
        return source_monthly_precipitation_mm(latitude, longitude)
    return app_model_monthly_precipitation_mm(latitude, longitude)


def monthly_wind(latitude, longitude):
    """The mean (east, north) 10 m wind of January to December, as a 12 x 2 array in m/s"""
    if use_source():
        return source_monthly_wind(latitude, longitude)
    return app_model_monthly_wind(latitude, longitude)


def monthly_cloud(latitude, longitude):
    """The mean fraction of the sky covered by cloud (0 to 1) of January to December"""
    if use_source():
        return source_monthly_cloud(latitude, longitude)
    return app_model_monthly_cloud(latitude, longitude)


def at_elevation(temperatures, elevation_m):
    """Sea level temperatures cooled to an elevation, as Meteorology.getTemperatureAtElevation does"""
    cooled = np.float32(temperatures) - np.float32(LAPSE_RATE_C_PER_M) * np.float32(elevation_m)
    return np.maximum(cooled, np.float32(ABSOLUTE_ZERO_C))


def month_day_values(year, monthly):
    """The monthly values as (days from July 1 of the year, value) from November before to February after the year"""
    middle = date(year, 7, 1)
    months = [(year - 1, 11), (year - 1, 12)] + [(year, m) for m in range(1, 13)] + [(year + 1, 1), (year + 1, 2)]
    days = np.array([(date(y, m, 15) - middle).days for y, m in months], dtype=np.float32)
    values = np.array([monthly[m - 1] for _, m in months], dtype=np.float32)
    return middle, days, values


def interpolate_monthly(year, monthly, days_from_middle):
    """MonthlyValueInterpolator: the cubic through the 2 monthly values on each side of the day"""
    _, days, values = month_day_values(year, monthly)
    x = np.asarray(days_from_middle, dtype=np.float32)
    last_before = np.searchsorted(days, x, side="right") - 1
    start = np.clip(last_before - 1, 0, len(days) - 4)
    result = np.zeros(len(x), dtype=np.float32)
    for k in range(4):
        weight = np.ones(len(x), dtype=np.float32)
        for m in range(4):
            if m != k:
                weight *= (x - days[start + m]) / (days[start + k] - days[start + m])
        result += weight * values[start + k]
    return result


def dates_of_year(year):
    return [date(year, 1, 1) + timedelta(days=i) for i in range((date(year + 1, 1, 1) - date(year, 1, 1)).days)]


def daily_temperature_ranges(monthly_ranges, elevation_m, year):
    """Every date of the year mapped to the (low, high) mean daily temperature in C cooled to the elevation"""
    dates = dates_of_year(year)
    days = [(d - date(year, 7, 1)).days for d in dates]
    low = interpolate_monthly(year, monthly_ranges[:, 0], days)
    high = interpolate_monthly(year, monthly_ranges[:, 1], days)
    low, high = np.minimum(low, high), np.maximum(low, high)
    return dict(zip(dates, zip(at_elevation(low, elevation_m), at_elevation(high, elevation_m))))


def daily_values(monthly, year):
    """Every date of the year mapped to the columns of the monthly values (12 x n), each interpolated separately"""
    dates = dates_of_year(year)
    days = [(d - date(year, 7, 1)).days for d in dates]
    columns = np.column_stack([interpolate_monthly(year, monthly[:, i], days) for i in range(monthly.shape[1])])
    return dict(zip(dates, columns))
