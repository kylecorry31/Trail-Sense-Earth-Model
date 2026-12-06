import json
import os
import time
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import requests

from scripts import progress

def get_closest_station(latitude, longitude):
    url = "https://api.tidesandcurrents.noaa.gov/mdapi/prod/webapi/stations.json"
    response = requests.get(url)
    data = json.loads(response.text)

    closest_station = None
    closest_distance = 1e9
    for station in data["stations"]:
        station_latitude = station["lat"]
        station_longitude = station["lng"]
        distance = (latitude - station_latitude) ** 2 + (longitude - station_longitude) ** 2
        if distance < closest_distance:
            closest_station = station
            closest_distance = distance
        
    return (closest_station["id"], closest_station["name"], closest_station["state"])

def get_harmonic_constituents(station_id):
    url = f"https://api.tidesandcurrents.noaa.gov/mdapi/prod/webapi/stations/{station_id}/harcon.json"

    # TODO: Load MTL/MLLW from the station metadata (MTL - MLLW)

    response = requests.get(url)
    data = json.loads(response.text)

    units = data["units"]
    # if units is feet, convert to meters
    amplitude_to_meters = 0.3048 if units == "feet" else 1

    constituents = []
    for constituent in data["HarmonicConstituents"]:
        constituents.append(
            {
                "number": constituent["number"],
                "amplitude": constituent["amplitude"] * amplitude_to_meters,
                "phase": constituent["phase_GMT"],
            }
        )

    z0 = get_z0(station_id)
    constituents.append({
        "number": 0,
        "amplitude": z0,
        "phase": 0
    })

    constituents = list(sorted(constituents, key=lambda x: x["number"]))

    return "Constituent,Amplitude,Phase\n" + "\n".join([ f"{c['number']},{c['amplitude']},{c['phase']}" for c in constituents ])

def get_lunitidal_interval(station_id):
    url = f"https://api.tidesandcurrents.noaa.gov/mdapi/prod/webapi/stations/{station_id}/datums.json"

    response = requests.get(url)
    data = json.loads(response.text)

    low = None
    high = None

    for datum in data["datums"]:
        if datum["name"] == "LWI":
            low = datum["value"]
        if datum["name"] == "HWI":
            high = datum["value"]

    return (low, high)

def get_z0(station_id):
    url = f"https://api.tidesandcurrents.noaa.gov/mdapi/prod/webapi/stations/{station_id}/datums.json"

    response = requests.get(url)
    data = json.loads(response.text)

    units = data["units"]
    # if units is feet, convert to meters
    amplitude_to_meters = 0.3048 if units == "feet" else 1

    mtl = None
    mllw = None

    for datum in data["datums"]:
        if datum["name"] == "MTL":
            mtl = datum["value"] * amplitude_to_meters
        
        if datum["name"] == "MLLW":
            mllw = datum["value"] * amplitude_to_meters

    return mtl - mllw

harmonic_constants_path = "source/noaa/harmonic_constants.json"


def download_harmonic_constants():
    """Downloads the harmonic constants (metric, Greenwich phase lags) of every NOAA harmonic station once."""
    if os.path.exists(harmonic_constants_path):
        return
    os.makedirs(os.path.dirname(harmonic_constants_path), exist_ok=True)
    url = "https://api.tidesandcurrents.noaa.gov/mdapi/prod/webapi/stations.json?type=harcon"
    stations = requests.get(url).json()["stations"]
    output = {}

    def get(station):
        url = (f"https://api.tidesandcurrents.noaa.gov/mdapi/prod/webapi/stations/{station['id']}/harcon.json"
               "?units=metric")
        for _ in range(3):
            try:
                return station, requests.get(url, timeout=30).json()
            except (requests.RequestException, ValueError):
                time.sleep(2)
        return station, None

    with progress.progress("Downloading NOAA harmonic constants", len(stations)) as pbar:
        with ThreadPoolExecutor(4) as executor:
            for station, data in executor.map(get, stations):
                if data and data.get("HarmonicConstituents"):
                    output[station["id"]] = {
                        "lat": station["lat"],
                        "lon": station["lng"],
                        "constituents": {c["name"]: [c["amplitude"], c["phase_GMT"]] for c in data["HarmonicConstituents"]},
                    }
                pbar.update(1)
    failed = len(stations) - len(output)
    if failed > len(stations) / 100:
        raise RuntimeError(f"Could not download the harmonic constants of {failed} stations, try again later")
    with open(harmonic_constants_path, "w") as f:
        json.dump(output, f)


def load_harmonic_constants(constituents):
    """
    The NOAA harmonic stations, as (ids, latitudes, longitudes, {constituent: complex phasors in cm with Greenwich phase
    lags}). A constituent a station has no value for is 0.
    """
    download_harmonic_constants()
    with open(harmonic_constants_path) as f:
        stations = json.load(f)
    ids = list(stations)
    latitudes = np.array([stations[i]["lat"] for i in ids], dtype=float)
    longitudes = np.array([stations[i]["lon"] for i in ids], dtype=float)
    phasors = {}
    for c in constituents:
        values = [stations[i]["constituents"].get(c, [0, 0]) for i in ids]
        phasors[c] = np.array([a * 100 * np.exp(1j * np.radians(p)) for a, p in values], dtype=np.complex128)
    return ids, latitudes, longitudes, phasors
