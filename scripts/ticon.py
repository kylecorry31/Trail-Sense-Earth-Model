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


def load(constituents, ignored_gauges=(), gauge_type="Coastal"):
    """
    The TICON-4 tide gauges of a type ("Coastal", "River" or "Lake") without any quality issues, with the longest records first, as (names, countries
    (ISO 3166 alpha-3), latitudes, longitudes, {constituent: complex phasors in cm with Greenwich phase lags}). A
    constituent a gauge has no value for is 0.
    """
    data = pd.read_csv(path)
    data = data[
        (data["type"] == gauge_type)
        & (data["record_quality"] == "No obvious issues")
        & ~data["tide_gauge_name"].isin(ignored_gauges)
        & data["con"].isin(constituents)
    ]
    data = data.assign(
        lon=(data["lon"] + 180) % 360 - 180,
        real=data["amp"] * np.cos(np.radians(data["pha"])),
        imag=data["amp"] * np.sin(np.radians(data["pha"])),
    )
    key = ["tide_gauge_name", "country", "lat", "lon"]
    years = data.groupby(key)["years_of_obs"].max()
    order = years.sort_values(ascending=False, kind="stable").index
    real = data.pivot_table(index=key, columns="con", values="real", fill_value=0).reindex(order)
    imag = data.pivot_table(index=key, columns="con", values="imag", fill_value=0).reindex(order)
    names, countries, latitudes, longitudes = (order.get_level_values(i).to_numpy() for i in range(4))
    phasors = {
        c: (real[c].to_numpy() + 1j * imag[c].to_numpy()) if c in real else np.zeros(len(names), np.complex128)
        for c in constituents
    }
    return names, countries, latitudes.astype(float), longitudes.astype(float), phasors


def record_info(names):
    """The year the record of each TICON-4 gauge ended, and whether it comes from GESLA's data archaeology (digitized paper records)."""
    data = pd.read_csv(path, usecols=["tide_gauge_name", "end_date", "gesla_source"]).drop_duplicates("tide_gauge_name")
    data = data.set_index("tide_gauge_name").loc[list(names)]
    end_years = pd.to_datetime(data["end_date"], format="%d/%m/%Y").dt.year.to_numpy()
    from_archive = data["gesla_source"].str.startswith("gesla4.DA").to_numpy()
    return end_years, from_archive
