"""
Keeps the slow-to-build training data of the weather model on disk. An entry is reused only when the code that
builds the data (not the code that trains on it), the station files and the options it was built from are unchanged.
"""
import hashlib
import os
import pickle
import time

from scripts.weather import paths

DIRECTORY = os.environ.get("WEATHER_DATA_CACHE", os.path.join(paths.ROOT, "output", "weather-cache"))
DATA_CODE = ("scripts/weather/climate.py", "scripts/weather/components.py", "scripts/weather/dataset.py",
             "scripts/weather/features.py", "scripts/weather/global_stations.csv", "scripts/weather/network.py",
             "scripts/weather/outputs.py", "scripts/weather/paths.py", "scripts/weather/stations.py")


def fingerprint(options):
    digest = hashlib.sha256()
    for name in DATA_CODE:
        digest.update(name.encode())
        digest.update(open(os.path.join(paths.ROOT, name), "rb").read())
    for entry in sorted(os.scandir(paths.STATIONS), key=lambda e: e.name):
        digest.update(f"{entry.name}{entry.stat().st_size}{int(entry.stat().st_mtime)}".encode())
    digest.update(repr(options).encode())
    return digest.hexdigest()[:20]


def cached(name, options, compute):
    os.makedirs(DIRECTORY, exist_ok=True)
    path = os.path.join(DIRECTORY, f"{name}_{fingerprint(options)}.pkl")
    if os.path.exists(path):
        started = time.time()
        with open(path, "rb") as file:
            value = pickle.load(file)
        print(f"[cache] loaded {name} in {time.time() - started:.0f}s", flush=True)
        return value
    value = compute()
    temporary = path + ".tmp"
    with open(temporary, "wb") as file:
        pickle.dump(value, file, protocol=pickle.HIGHEST_PROTOCOL)
    os.replace(temporary, path)
    return value
