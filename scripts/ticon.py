import os

import numpy as np
import pandas as pd
import requests

from scripts import progress

source_directory = "source/ticon"
path = f"{source_directory}/ticon-4.csv"


def download():
    os.makedirs(source_directory, exist_ok=True)
    with progress.progress("Downloading TICON-4", 1) as pbar:
        if not os.path.exists(path):
            r = requests.get("https://www.seanoe.org/data/00980/109129/data/122848.csv", allow_redirects=True)
            r.raise_for_status()
            with open(path, "wb") as f:
                f.write(r.content)
        pbar.update(1)


def load(constituents, countries, ignored_gauges=(), types=("Coastal", "River")):
    """
    The TICON-4 tide gauges of the given countries (ISO 3166 alpha-3), as (names, latitudes, longitudes,
    {constituent: complex phasors in cm with Greenwich phase lags}). A constituent a gauge has no value for is 0.
    """
    data = pd.read_csv(path)
    data = data[
        data["country"].isin(countries)
        & data["type"].isin(types)
        & ~data["tide_gauge_name"].isin(ignored_gauges)
        & data["con"].isin(constituents)
    ]
    data = data.assign(
        lon=(data["lon"] + 180) % 360 - 180,
        real=data["amp"] * np.cos(np.radians(data["pha"])),
        imag=data["amp"] * np.sin(np.radians(data["pha"])),
    )
    real = data.pivot_table(index=["tide_gauge_name", "lat", "lon"], columns="con", values="real", fill_value=0)
    imag = data.pivot_table(index=["tide_gauge_name", "lat", "lon"], columns="con", values="imag", fill_value=0)
    names = real.index.get_level_values(0).to_numpy()
    latitudes = real.index.get_level_values(1).to_numpy(dtype=float)
    longitudes = real.index.get_level_values(2).to_numpy(dtype=float)
    phasors = {
        c: (real[c].to_numpy() + 1j * imag[c].to_numpy()) if c in real else np.zeros(len(names), np.complex128)
        for c in constituents
    }
    return names, latitudes, longitudes, phasors
