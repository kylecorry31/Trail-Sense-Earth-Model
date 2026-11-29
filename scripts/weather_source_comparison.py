"""
How far the climate inputs of the weather model (the MERRA-2 and ERA5 normals) are from the app's temperature and
precipitation models at the weather stations.

Usage: python -m scripts.weather_source_comparison
"""
import numpy as np

from scripts import weather_climate, weather_stations

DAILY_YEAR = 2023


def summarize(name, differences):
    absolute = np.abs(np.asarray(differences, dtype=np.float64))
    print(f"{name:<22} max {absolute.max():10.4f}  median {np.median(absolute):10.4f}  mean {absolute.mean():10.4f}")


def compare_climate(stations):
    differences = {name: [] for name in ("monthly low C", "monthly high C", "monthly precipitation mm",
                                         "daily low C", "daily high C")}
    for station in stations:
        latitude, longitude = station["latitude"], station["longitude"]
        source = weather_climate.source_monthly_temperature_ranges(latitude, longitude)
        model = weather_climate.app_model_monthly_temperature_ranges(latitude, longitude)
        differences["monthly low C"].extend(source[:, 0] - model[:, 0])
        differences["monthly high C"].extend(source[:, 1] - model[:, 1])
        differences["monthly precipitation mm"].extend(
            weather_climate.source_monthly_precipitation_mm(latitude, longitude)
            - weather_climate.app_model_monthly_precipitation_mm(latitude, longitude))
        source_daily = weather_climate.daily_temperature_ranges(source, station["elevation_m"], DAILY_YEAR)
        model_daily = weather_climate.daily_temperature_ranges(model, station["elevation_m"], DAILY_YEAR)
        for day, (low, high) in source_daily.items():
            differences["daily low C"].append(low - model_daily[day][0])
            differences["daily high C"].append(high - model_daily[day][1])
    print(f"Climate inputs, source minus app model ({len(stations)} stations)")
    for name, values in differences.items():
        summarize(name, values)


if __name__ == "__main__":
    all_stations = weather_stations.load_stations()
    compare_climate(all_stations)
