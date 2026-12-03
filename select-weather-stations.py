"""
Adds weather stations so the training data covers the globe instead of the regions the hand picked stations are in.

python select-weather-stations.py [--directory DIR] [--attempts N] [--threads N] [--limit N] [--merge]

Writes the stations to DIR (by default source/weather-global: stations.csv, one .csv.gz per station and
selected.csv with the series to add to weather_stations.SERIES). It can be stopped and restarted, and skips the cells
it has already decided on (rejected.csv lists the stations that weren't good enough and why).

--merge moves the selected stations into source/weather and lists their series in scripts/weather/global_stations.csv,
which weather_stations.SERIES reads.
"""
import argparse
import csv
import math
import os
import re
import shutil
import threading
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

from scripts.weather import climate as weather_climate, stations as weather_stations
from scripts.weather.paths import ROOT, STATIONS

CELL_DEGREES = 5
MIN_FILE_BYTES = 2.5e6
MAX_FILE_BYTES = 20e6
HOURS_IN_LEAP_YEAR = 8784
MIN_PRESSURE_HOURS = 0.85
MIN_WIND_SHARE = 0.9
MIN_SKY_SHARE = 0.7
MIN_DAYS = 300
# WHY: A station that reports no precipitation would label every wet hour dry. Stations kept so far report rain in at
# least 2% of hours wherever the climate has 250 mm of precipitation a year.
WET_CLIMATE_MM = 250
MIN_WET_SHARE = 0.012
HISTORY_URL = "https://www.ncei.noaa.gov/pub/data/noaa/isd-history.csv"
LISTING_URL = "https://noaa-global-hourly-pds.s3.amazonaws.com/?list-type=2&max-keys=1000&prefix="
SELECTED_COLUMNS = ["id", "source", "station", "description"]
lock = threading.Lock()


def cell_of(latitude, longitude):
    band = int((latitude + 90) // CELL_DEGREES)
    centre = -90 + (band + 0.5) * CELL_DEGREES
    columns = max(1, round(360 * math.cos(math.radians(centre)) / CELL_DEGREES))
    return band, int(((longitude + 180) % 360) // (360 / columns))


def download_inventory(directory):
    """The ISD stations with data in weather_stations.ISD_YEAR, as {station: (name, country, icao, lat, lon, bytes)}"""
    os.makedirs(directory, exist_ok=True)
    history = os.path.join(directory, "isd-history.csv")
    if not os.path.exists(history):
        urllib.request.urlretrieve(HISTORY_URL, history)
    listing = os.path.join(directory, f"listing-{weather_stations.ISD_YEAR}.csv")
    if not os.path.exists(listing):
        token, sizes = None, []
        while True:
            url = f"{LISTING_URL}{weather_stations.ISD_YEAR}/" + (
                "&continuation-token=" + urllib.parse.quote(token) if token else "")
            text = urllib.request.urlopen(url, timeout=120).read().decode()
            sizes += re.findall(r"<Key>\d+/(\w+)\.csv</Key>.*?<Size>(\d+)</Size>", text)
            match = re.search(r"<NextContinuationToken>(.*?)</NextContinuationToken>", text)
            if not match:
                break
            token = match.group(1)
        with open(listing, "w", newline="") as f:
            csv.writer(f).writerows(sizes)
    with open(listing) as f:
        sizes = {station: int(size) for station, size in csv.reader(f)}
    inventory = {}
    with open(history) as f:
        for row in csv.DictReader(f):
            station = row["USAF"] + row["WBAN"]
            try:
                latitude, longitude = float(row["LAT"]), float(row["LON"])
            except ValueError:
                continue
            if station in sizes and (latitude, longitude) != (0, 0) and abs(latitude) <= 90 and abs(longitude) <= 180:
                inventory[station] = (row["STATION NAME"], row["CTRY"], row["ICAO"], latitude, longitude, sizes[station])
    return inventory


def rejection(observations, latitude, longitude):
    """Why the observations can't label the weather, or None when they can"""
    days = len({o["time"][:10] for o in observations})
    if days < MIN_DAYS:
        return f"only {days} days"
    pressure_hours = len({o["time"][:13] for o in observations if o["pressure"] != ""})
    if pressure_hours < MIN_PRESSURE_HOURS * HOURS_IN_LEAP_YEAR:
        return f"pressure in {pressure_hours / HOURS_IN_LEAP_YEAR:.0%} of hours"
    wind = sum(o["wind"] != "" for o in observations) / len(observations)
    if wind < MIN_WIND_SHARE:
        return f"wind in {wind:.0%} of reports"
    sky = sum(o["sky"] != "" for o in observations) / len(observations)
    if sky < MIN_SKY_SHARE:
        return f"sky in {sky:.0%} of reports"
    annual_mm = sum(weather_climate.monthly_precipitation_mm(latitude, longitude))
    wet = sum(weather_stations.Weather({
        "weather": o["weather"], "precipitation_mm": o["precipitation"], "gust_kt": o["gust"], "wind_kt": o["wind"],
        "sky_cover": o["sky"]}).wet for o in observations) / len(observations)
    if annual_mm >= WET_CLIMATE_MM and wet < MIN_WET_SHARE:
        return f"rain in {wet:.1%} of reports with {annual_mm:.0f} mm a year"
    return None


def series_id(station, icao, taken):
    chosen = icao if icao and icao not in taken else station
    taken.add(chosen)
    return chosen


def describe(name, country):
    return f"{name.title()}, {country}" if country else name.title()


def read_rows(path):
    if not os.path.exists(path):
        return []
    with open(path, newline="") as f:
        return list(csv.reader(f))[1:]


def append_row(path, header, row):
    new = not os.path.exists(path)
    with lock, open(path, "a", newline="") as f:
        writer = csv.writer(f)
        if new:
            writer.writerow(header)
        writer.writerow(row)


def try_cell(cell, candidates, directory, taken, attempts):
    for station, (name, country, icao, latitude, longitude, size) in candidates[:attempts]:
        try:
            observations, (lat, lon, elevation) = weather_stations.download_isd(station)
        except Exception as error:
            append_row(os.path.join(directory, "rejected.csv"), ["cell", "station", "reason"],
                       [cell, station, f"download failed: {error}"])
            continue
        reason = rejection(observations, float(lat), float(lon)) if observations else "no observations"
        if reason:
            append_row(os.path.join(directory, "rejected.csv"), ["cell", "station", "reason"], [cell, station, reason])
            print(f"{cell} {station} {name}: rejected, {reason}", flush=True)
            continue
        with lock:
            chosen = series_id(station, icao, taken)
        weather_stations.save_series(directory, chosen, observations)
        description = describe(name, country)
        append_row(os.path.join(directory, "stations.csv"),
                   ["id", "latitude", "longitude", "elevation_m", "description"],
                   [chosen, lat, lon, elevation, description])
        append_row(os.path.join(directory, "selected.csv"), SELECTED_COLUMNS, [chosen, "isd", station, description])
        print(f"{cell} {chosen} {description}: kept", flush=True)
        return
    append_row(os.path.join(directory, "rejected.csv"), ["cell", "station", "reason"], [cell, "", "no station left"])


def merge(directory):
    selected = read_rows(os.path.join(directory, "selected.csv"))
    added = {row[0] for row in read_rows(os.path.join(STATIONS, "stations.csv"))}
    new_stations = [row for row in read_rows(os.path.join(directory, "stations.csv")) if row[0] not in added]
    for row in new_stations:
        shutil.copy(os.path.join(directory, f"{row[0]}.csv.gz"), STATIONS)
    with open(os.path.join(STATIONS, "stations.csv"), "a", newline="") as f:
        csv.writer(f).writerows(new_stations)
    with open(weather_stations.GLOBAL_SERIES_PATH, "w", newline="") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(SELECTED_COLUMNS)
        writer.writerows(sorted(selected))
    print(f"Merged {len(new_stations)} stations")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--directory", default=os.path.join(ROOT, "source", "weather-global"))
    parser.add_argument("--attempts", type=int, default=3)
    parser.add_argument("--threads", type=int, default=3)
    parser.add_argument("--limit", type=int, help="the most cells to try, to test")
    parser.add_argument("--merge", action="store_true")
    arguments = parser.parse_args()
    directory = arguments.directory
    if arguments.merge:
        merge(directory)
        return
    inventory = download_inventory(os.path.join(directory, "inventory"))

    existing = weather_stations.load_stations()
    covered = {cell_of(s["latitude"], s["longitude"]) for s in existing}
    decided = {tuple(map(int, re.findall(r"\d+", row[0]))) for row in read_rows(os.path.join(directory, "rejected.csv"))
               if row[2] == "no station left"}
    selected = read_rows(os.path.join(directory, "selected.csv"))
    taken = {s["id"] for s in existing} | {row[0] for row in selected}
    by_station = {s[2]: cell_of(*(inventory[s[2]][3:5])) for s in weather_stations.SERIES if s[1] == "isd" and s[2] in inventory}
    covered |= set(by_station.values())
    covered |= {cell_of(inventory[row[2]][3], inventory[row[2]][4]) for row in selected if row[2] in inventory}
    covered |= decided

    cells = {}
    for station, (name, country, icao, latitude, longitude, size) in inventory.items():
        cell = cell_of(latitude, longitude)
        if cell not in covered and MIN_FILE_BYTES <= size <= MAX_FILE_BYTES:
            cells.setdefault(cell, []).append((station, inventory[station]))
    tried = {row[1] for row in read_rows(os.path.join(directory, "rejected.csv"))}
    work = []
    for cell, candidates in sorted(cells.items()):
        candidates = [c for c in candidates if c[0] not in tried]
        candidates.sort(key=lambda c: (bool(c[1][2]), c[1][5]), reverse=True)
        work.append((cell, candidates))
    work = work[:arguments.limit]
    print(f"{len(existing)} stations cover {len(covered)} cells; {len(work)} empty cells have candidates", flush=True)
    with ThreadPoolExecutor(arguments.threads) as pool:
        list(pool.map(lambda w: try_cell(w[0], w[1], directory, taken, arguments.attempts), work))


if __name__ == "__main__":
    main()
