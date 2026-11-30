import csv
import sys
from collections import defaultdict
from datetime import date
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts import weather_climate

DATA = Path(__file__).resolve().parent / "data" / "weather"
# WHY: The exported normals of CYZV were read at a slightly different coordinate than the one in stations.csv, which is
# on the edge of a precipitation pixel
UNMATCHED_STATIONS = {"CYZV"}


def read_csv(name):
    with open(DATA / name) as f:
        return list(csv.DictReader(f))


def stations():
    return {row["id"]: row for row in read_csv("stations.csv") if row["id"] not in UNMATCHED_STATIONS}


def app_normals():
    normals = defaultdict(dict)
    for row in read_csv("climate_normals.csv"):
        normals[row["id"]][int(row["month"])] = (float(row["low_c"]), float(row["high_c"]), float(row["precipitation_mm"]))
    return normals


def test_app_model_monthly_normals_match_the_app():
    expected = app_normals()
    for station_id, station in stations().items():
        latitude, longitude = float(station["latitude"]), float(station["longitude"])
        temperatures = weather_climate.app_model_monthly_temperature_ranges(latitude, longitude)
        precipitation = weather_climate.app_model_monthly_precipitation_mm(latitude, longitude)
        for month in range(1, 13):
            low, high, millimeters = expected[station_id][month]
            assert temperatures[month - 1, 0] == pytest.approx(low, abs=2e-3), (station_id, month)
            assert temperatures[month - 1, 1] == pytest.approx(high, abs=2e-3), (station_id, month)
            assert precipitation[month - 1] == pytest.approx(millimeters, abs=2e-3), (station_id, month)


def test_daily_temperatures_match_the_app():
    normals = app_normals()
    daily = defaultdict(dict)
    for row in read_csv("climate_features_sample.csv"):
        daily[row["id"]][date.fromisoformat(row["date"])] = (float(row["low_c"]), float(row["high_c"]))
    for station_id, expected in daily.items():
        monthly = np.array([normals[station_id][m][:2] for m in range(1, 13)], np.float32)
        elevation = float(read_station(station_id)["elevation_m"])
        for year in {d.year for d in expected}:
            actual = weather_climate.daily_temperature_ranges(monthly, elevation, year)
            for d, (low, high) in expected.items():
                if d.year == year:
                    assert actual[d][0] == pytest.approx(low, abs=5e-4), (station_id, d)
                    assert actual[d][1] == pytest.approx(high, abs=5e-4), (station_id, d)


def read_station(station_id):
    return next(row for row in read_csv("stations.csv") if row["id"] == station_id)


def test_cools_a_kilometer_by_6_5_degrees():
    assert weather_climate.at_elevation(np.float32([10]), 1000)[0] == pytest.approx(3.5)


def test_reads_the_corner_of_the_map_without_failing():
    for latitude, longitude in [(-90, -180), (90, 179.9), (0, 180), (-89.9, 179.5)]:
        assert np.isfinite(weather_climate.app_model_monthly_temperature_ranges(latitude, longitude)).all()
        assert np.isfinite(weather_climate.app_model_monthly_wind(latitude, longitude)).all()
        assert np.isfinite(weather_climate.app_model_monthly_cloud(latitude, longitude)).all()
        if weather_climate.source_available():
            assert np.isfinite(weather_climate.source_monthly_temperature_ranges(latitude, longitude)).all()
            assert np.isfinite(weather_climate.source_monthly_wind(latitude, longitude)).all()
            assert np.isfinite(weather_climate.source_monthly_cloud(latitude, longitude)).all()


@pytest.mark.skipif(not weather_climate.source_available(), reason="the climate normals in images/ are not generated")
def test_source_climate_is_close_to_the_app_models():
    for station_id, station in stations().items():
        latitude, longitude = float(station["latitude"]), float(station["longitude"])
        source = weather_climate.source_monthly_temperature_ranges(latitude, longitude)
        model = weather_climate.app_model_monthly_temperature_ranges(latitude, longitude)
        assert np.abs(source - model).max() < 1.5, station_id
        source_mm = weather_climate.source_monthly_precipitation_mm(latitude, longitude)
        model_mm = weather_climate.app_model_monthly_precipitation_mm(latitude, longitude)
        assert np.abs(source_mm - model_mm).max() < 150, station_id
        source_wind = weather_climate.source_monthly_wind(latitude, longitude)
        model_wind = weather_climate.app_model_monthly_wind(latitude, longitude)
        assert np.abs(source_wind - model_wind).max() < 1.5, station_id
        source_cloud = weather_climate.source_monthly_cloud(latitude, longitude)
        model_cloud = weather_climate.app_model_monthly_cloud(latitude, longitude)
        assert np.abs(source_cloud - model_cloud).max() < 0.15, station_id


@pytest.mark.skipif(not weather_climate.source_available(), reason="the climate normals in images/ are not generated")
def test_source_precipitation_converts_meters_per_day_to_millimeters_per_month():
    latitude, longitude = 42.36, -71.0
    row, column = int((90 - latitude) / 0.25), int((longitude + 180) / 0.25)
    january = weather_climate.normals("total_precipitation")[0, row, column]

    assert weather_climate.source_monthly_precipitation_mm(latitude, longitude)[0] == pytest.approx(january * 1000 * 31)


def test_daily_values_pass_through_the_middle_of_each_month():
    monthly = np.column_stack([np.arange(12, dtype=np.float32), np.full(12, 5, np.float32)])
    daily = weather_climate.daily_values(monthly, 2023)

    assert daily[date(2023, 3, 15)][0] == pytest.approx(2, abs=1e-4)
    assert daily[date(2023, 8, 15)][1] == pytest.approx(5, abs=1e-4)
